"""Tests for custom_components.luxtronik2.registry_cleanup."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
import json
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch
import warnings

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TIMEOUT, Platform
from homeassistant.helpers.entity_registry import RegistryEntryDisabler
import pytest

from conftest import make_coordinator_data
from custom_components.luxtronik2 import _MIN_MIGRATABLE_VERSION, MIGRATION_ADDED_IN
from custom_components.luxtronik2.const import (
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    CONFIG_ENTRY_VERSION,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    LUX_NO_VALUE,
    DeviceKey,
    SensorKey as SK,
)
from custom_components.luxtronik2.coordinator import LuxtronikCoordinator
from custom_components.luxtronik2.lux_overrides import PARSED_COUNT_ATTR
from custom_components.luxtronik2.registry_cleanup import (
    AIR_SOURCE_FLOW_RATE,
    CHARGING_PUMP_CIRCULATION_SENSOR,
    CLEANUP_RULES,
    DISABLED_ENTITY_GROUPS,
    EFFICIENCY_PUMP_PERCENTAGE_SENSORS,
    LEGACY_SMART_GRID_SWITCH,
    NEWLY_GATED_ENTITIES,
    REPLACED_COMPRESSOR_FREQUENCY,
    SOUGHT_ENTITIES_ENABLED,
    UNCONFIGURED_MIXING_CIRCUIT,
    UNDETECTED_SOLAR,
    UNSUPPORTED_ENTITIES,
    WITHDRAWN_VENTILATION_SCHEDULES,
    CleanupRule,
    Enable,
    Lifetime,
    Removal,
    async_remove_stale_entities,
    release_date,
    retirement_due,
)

_ENTRY_DATA = {
    CONF_HOST: "192.168.1.100",
    CONF_PORT: DEFAULT_PORT,
    CONF_TIMEOUT: DEFAULT_TIMEOUT,
    CONF_MAX_DATA_LENGTH: DEFAULT_MAX_DATA_LENGTH,
    CONF_HA_SENSOR_PREFIX: DOMAIN,
}

_ENTITY_REGISTRY = "custom_components.luxtronik2.registry_cleanup.er.async_get"


def _mock_entry(prefix: str = DOMAIN):
    entry = MagicMock()
    entry.data = {**_ENTRY_DATA, CONF_HA_SENSOR_PREFIX: prefix}
    entry.entry_id = "test_entry_id"
    entry.options = {}
    # A MagicMock attribute is truthy: the re-enable would always skip.
    entry.pref_disable_new_entities = False
    return entry


def _fake_registry(
    registered: dict[str, str],
    disabled: dict[str, RegistryEntryDisabler | None] | None = None,
) -> MagicMock:
    """An entity registry holding `registered` (unique id -> entity id).

    `disabled` maps an entity id to its `disabled_by`; an entity id missing
    from it reads as enabled.
    """
    disabled = disabled or {}
    ent_reg = MagicMock()
    ent_reg.async_get_entity_id.side_effect = lambda _platform, _domain, uid: (
        registered.get(uid)
    )
    ent_reg.async_get.side_effect = lambda entity_id: (
        MagicMock(disabled_by=disabled.get(entity_id))
        if entity_id in registered.values()
        else None
    )
    return ent_reg


def _rule(name: str, *removals: Removal) -> CleanupRule:
    return CleanupRule(
        name=name,
        issue=None,
        added_in="2026.12.06",
        lifetime=Lifetime.ONE_OFF,
        candidates=lambda _ctx: removals,
    )


def _run(ent_reg, rules, entry=None, coordinator=None) -> list[str]:
    with patch(_ENTITY_REGISTRY, return_value=ent_reg):
        async_remove_stale_entities(
            MagicMock(), entry or _mock_entry(), coordinator or MagicMock(), rules
        )
    return [c.args[0] for c in ent_reg.async_remove.call_args_list]


# ===========================================================================
# The runner
# ===========================================================================


class TestRunner:
    def test_runner_removes_each_registered_candidate_and_logs_it(self, caplog):
        ent_reg = _fake_registry({"sensor.luxtronik2_a": "sensor.renamed"})
        rule = _rule("a", Removal(Platform.SENSOR, "a", "Removed %s - gone"))
        with caplog.at_level(logging.INFO):
            removed = _run(ent_reg, (rule,))
        assert removed == ["sensor.renamed"]
        assert "Removed sensor.renamed - gone" in caplog.text

    def test_runner_uses_the_entry_prefix(self):
        ent_reg = _fake_registry({})
        rule = _rule("a", Removal(Platform.SENSOR, "a", "Removed %s"))
        _run(ent_reg, (rule,), entry=_mock_entry("luxtronik"))
        ent_reg.async_get_entity_id.assert_called_once_with(
            "sensor", DOMAIN, "sensor.luxtronik_a"
        )

    def test_runner_skips_unregistered_candidates(self, caplog):
        ent_reg = _fake_registry({})
        rule = _rule("a", Removal(Platform.SENSOR, "a", "Removed %s"))
        with caplog.at_level(logging.INFO):
            removed = _run(ent_reg, (rule,))
        assert removed == []
        assert not [r for r in caplog.records if r.levelno == logging.INFO]

    def test_runner_runs_rules_in_table_order(self):
        ent_reg = _fake_registry(
            {"switch.luxtronik2_b": "switch.b", "sensor.luxtronik2_a": "sensor.a"}
        )
        rules = (
            _rule("b", Removal(Platform.SWITCH, "b", "Removed %s")),
            _rule("a", Removal(Platform.SENSOR, "a", "Removed %s")),
        )
        assert _run(ent_reg, rules) == ["switch.b", "sensor.a"]

    def _enable(self, disabled_by, entry=None, registered=True):
        ent_reg = _fake_registry(
            {"sensor.luxtronik2_a": "sensor.a"} if registered else {},
            {"sensor.a": disabled_by},
        )
        rule = _rule("a", Enable(Platform.SENSOR, "a", "Enabled %s"))
        _run(ent_reg, (rule,), entry=entry)
        return ent_reg.async_update_entity

    def test_enable_clears_integration_disabled(self, caplog):
        with caplog.at_level(logging.INFO):
            update = self._enable(RegistryEntryDisabler.INTEGRATION)
        update.assert_called_once_with("sensor.a", disabled_by=None)
        assert "Enabled sensor.a" in caplog.text

    def test_enable_leaves_user_disabled_alone(self):
        self._enable(RegistryEntryDisabler.USER).assert_not_called()

    def test_enable_skips_enabled(self):
        self._enable(None).assert_not_called()

    def test_enable_skips_when_new_entities_are_disabled(self):
        """HA marks new entities INTEGRATION under this option too."""
        entry = _mock_entry()
        entry.pref_disable_new_entities = True
        self._enable(RegistryEntryDisabler.INTEGRATION, entry=entry).assert_not_called()

    def test_enable_skips_unregistered(self):
        self._enable(
            RegistryEntryDisabler.INTEGRATION, registered=False
        ).assert_not_called()


# ===========================================================================
# LEGACY_SMART_GRID_SWITCH
# ===========================================================================


class TestRemoveLegacySmartGridSwitch:
    """P1030 became a select, so its switch entity has to go (#500/#669).

    Left behind, HA restores it as an unavailable entity with no name, and
    any automation still calling switch.turn_on on it fails silently.
    """

    def test_removes_the_switch_entity(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = "switch.luxtronik2_smartgrid"
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                hass, entry, MagicMock(), (LEGACY_SMART_GRID_SWITCH,)
            )
        ent_reg.async_get_entity_id.assert_called_once_with(
            "switch", DOMAIN, "switch.luxtronik2_smartgrid"
        )
        ent_reg.async_remove.assert_called_once_with("switch.luxtronik2_smartgrid")

    def test_does_nothing_when_the_switch_was_never_registered(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                hass, entry, MagicMock(), (LEGACY_SMART_GRID_SWITCH,)
            )
        ent_reg.async_remove.assert_not_called()


class TestRemoveEfficiencyPumpPercentageSensors:
    """Pre-release 2026.11.30 made the series-3 efficiency pump percentages
    read-only sensors; they are numbers again (#904), so the sensor registry
    entries would linger as "no longer provided".
    """

    _UNIQUE_IDS = {
        "sensor.luxtronik2_efficiency_pump_nominal_percentage": "sensor.a",
        "sensor.luxtronik2_efficiency_pump_minimal_percentage": "sensor.b",
    }

    def test_removes_both_sensor_entities(self):
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda platform, domain, uid: (
            self._UNIQUE_IDS.get(uid)
            if (platform, domain) == ("sensor", DOMAIN)
            else None
        )
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(),
                _mock_entry(),
                MagicMock(),
                (EFFICIENCY_PUMP_PERCENTAGE_SENSORS,),
            )
        assert sorted(c.args[0] for c in ent_reg.async_remove.call_args_list) == [
            "sensor.a",
            "sensor.b",
        ]

    def test_does_nothing_when_never_registered(self):
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(),
                _mock_entry(),
                MagicMock(),
                (EFFICIENCY_PUMP_PERCENTAGE_SENSORS,),
            )
        ent_reg.async_remove.assert_not_called()


# ===========================================================================
# WITHDRAWN_VENTILATION_SCHEDULES
# ===========================================================================


class TestRemoveWithdrawnVentilationScheduleEntities:
    """The ventilation schedule text entities were withdrawn (#789).

    Releases 2026.08.15 - 2026.09.16 registered up to ten of them on a unit
    with a ventilation module, the active block enabled and the rest
    disabled by the integration. Nothing would ever touch those entries
    again: the active one would linger as "no longer provided", the others
    stay disabled forever. They never held a valid state, so nothing worth
    keeping is lost by removing them.
    """

    _KEYS = (
        "week",
        "weekday",
        "weekend",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    )

    def test_removes_every_registered_block(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        registered = {
            f"text.luxtronik2_timer_ventilation_schedule_{k}"
            for k in ("week", "monday")
        }
        ent_reg.async_get_entity_id.side_effect = lambda _d, _p, uid: (
            uid if uid in registered else None
        )
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                hass, entry, MagicMock(), (WITHDRAWN_VENTILATION_SCHEDULES,)
            )

        looked_up = {c.args[2] for c in ent_reg.async_get_entity_id.call_args_list}
        assert looked_up == {
            f"text.luxtronik2_timer_ventilation_schedule_{k}" for k in self._KEYS
        }
        assert all(
            c.args[:2] == ("text", DOMAIN)
            for c in ent_reg.async_get_entity_id.call_args_list
        )
        removed = {c.args[0] for c in ent_reg.async_remove.call_args_list}
        assert removed == registered

    def test_does_nothing_without_a_module(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                hass, entry, MagicMock(), (WITHDRAWN_VENTILATION_SCHEDULES,)
            )
        ent_reg.async_remove.assert_not_called()


# ===========================================================================
# UNCONFIGURED_MIXING_CIRCUIT
# ===========================================================================


def _mk_unique_ids(circuit: int, *, heating: bool, flow: bool) -> set[str]:
    ids: set[str] = set()
    if heating:
        ids |= {
            f"number.luxtronik2_heating_curve_circuit{circuit}_{part}_temperature"
            for part in ("end", "parallel_shift", "night")
        }
        ids.add(f"select.luxtronik2_heating_mode_mk{circuit}")
    if flow:
        ids |= {
            f"sensor.luxtronik2_flow_in_circuit{circuit}_temperature",
            f"sensor.luxtronik2_flow_in_circuit{circuit}_target_temperature",
        }
    return ids


_ALL_MK_UNIQUE_IDS = set().union(
    *(_mk_unique_ids(n, heating=True, flow=True) for n in (1, 2, 3))
)


class TestRemoveUnconfiguredMixingCircuitEntities:
    """A mixing circuit's entities go once its type says it is not configured.

    Until the circuit type gated them, the curves, mode selects and flow
    sensors of all three circuits were created on every heat pump; MK2 heats
    on only 2 of the 39 in the diagnostics corpus. The gate stops creating
    them, but existing registry entries would linger as "no longer provided"
    on the heating device - the clutter the gate is meant to remove (#880).
    """

    _MK_TYPES = ("ID_Einst_MK1Typ_akt", "ID_Einst_MK2Typ_akt", "ID_Einst_MK3Typ_akt")

    @classmethod
    def _coordinator(cls, types, *, missing=()):
        parameters = {
            **{
                name: value
                for name, value in zip(cls._MK_TYPES, types, strict=True)
                if value is not None
            },
            **{
                f"ID_Einst_HzMK{n}{part}_akt": 30.0
                for n in (1, 2, 3)
                for part in ("E", "ANH", "ABS")
            },
            **{f"ID_Ba_Hz_MK{n}_akt": 0 for n in (1, 2, 3)},
            "ID_Sollwert_KuCft1_akt": 20.0,
        }
        calculations = {
            **{f"ID_WEB_Temperatur_TFB{n}": 25.0 for n in (1, 2, 3)},
            **{f"ID_WEB_Sollwert_TVL_MK{n}": 30.0 for n in (1, 2, 3)},
        }
        for name in missing:
            parameters.pop(name, None)
            calculations.pop(name, None)
        hass = MagicMock()
        client = MagicMock()
        data = make_coordinator_data(parameters=parameters, calculations=calculations)
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=hass,
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )
        coord.data = data
        return coord

    @staticmethod
    async def _removed(coord, registered) -> set[str]:
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (UNCONFIGURED_MIXING_CIRCUIT,)
            )
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    @pytest.mark.asyncio
    async def test_removes_every_entity_of_unconfigured_circuits(self):
        coord = self._coordinator((0, 0, 0))
        assert await self._removed(coord, _ALL_MK_UNIQUE_IDS) == _ALL_MK_UNIQUE_IDS

    @pytest.mark.asyncio
    async def test_keeps_the_flow_sensors_of_a_cooling_circuit(self):
        coord = self._coordinator((3, 0, 0))
        removed = await self._removed(coord, _ALL_MK_UNIQUE_IDS)
        assert removed == _ALL_MK_UNIQUE_IDS - _mk_unique_ids(
            1, heating=False, flow=True
        )

    @pytest.mark.asyncio
    async def test_keeps_heating_circuits(self):
        coord = self._coordinator((1, 2, 4))
        assert await self._removed(coord, _ALL_MK_UNIQUE_IDS) == set()

    @pytest.mark.asyncio
    async def test_keeps_a_circuit_whose_type_is_not_returned(self):
        # Removing drops the user's name, area and labels: without the type
        # the circuit is not established as unconfigured.
        coord = self._coordinator((None, 0, 0))
        removed = await self._removed(coord, _ALL_MK_UNIQUE_IDS)
        assert removed == _ALL_MK_UNIQUE_IDS - _mk_unique_ids(
            1, heating=True, flow=True
        )

    @pytest.mark.asyncio
    async def test_keeps_an_entity_whose_own_register_is_not_returned(self):
        # On a configured circuit the gate also says no when the entity's own
        # register is missing; that is no reason to delete the entry.
        coord = self._coordinator((1, 1, 1), missing=("ID_WEB_Temperatur_TFB1",))
        assert await self._removed(coord, _ALL_MK_UNIQUE_IDS) == set()

    @pytest.mark.asyncio
    async def test_leaves_the_cooling_targets_alone(self):
        coord = self._coordinator((0, 0, 0))
        target = "number.luxtronik2_cooling_target_temperature_mk1"
        assert await self._removed(coord, {target}) == set()

    @pytest.mark.asyncio
    async def test_logs_only_the_entities_it_removed(self, caplog):
        coord = self._coordinator((1, 1, 0))
        caplog.clear()
        with caplog.at_level("INFO", logger="custom_components.luxtronik2"):
            removed = await self._removed(coord, _ALL_MK_UNIQUE_IDS)
        assert removed == _mk_unique_ids(3, heating=True, flow=True)
        assert sorted(r.getMessage() for r in caplog.records) == sorted(
            f"Removed {entity_id} - its mixing circuit is not configured"
            for entity_id in removed
        )


# ===========================================================================
# CHARGING_PUMP_CIRCULATION_SENSOR
# ===========================================================================


class TestRemoveChargingPumpCirculationSensor:
    """The circulation pump sensor goes where P0085 says charging pump (#880).

    It read the same output as dhw_charging_pump there, disabled by default.
    """

    _SENSOR = "binary_sensor.luxtronik2_dhw_circulation_pump"
    _CHARGING = "binary_sensor.luxtronik2_dhw_charging_pump"

    @staticmethod
    def _coordinator(p0085):
        parameters = {} if p0085 is None else {"ID_Einst_BWZIP_akt": p0085}
        client = MagicMock()
        data = make_coordinator_data(parameters=parameters)
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=MagicMock(),
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )
        coord.data = data
        return coord

    @staticmethod
    async def _removed(coord, registered) -> set[str]:
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (CHARGING_PUMP_CIRCULATION_SENSOR,)
            )
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    @pytest.mark.asyncio
    async def test_removes_the_sensor_when_p0085_is_charging_pump(self):
        assert await self._removed(self._coordinator(1), {self._SENSOR}) == {
            self._SENSOR
        }

    @pytest.mark.asyncio
    async def test_keeps_the_sensor_on_a_circulation_unit(self):
        assert await self._removed(self._coordinator(0), {self._SENSOR}) == set()

    @pytest.mark.asyncio
    async def test_keeps_the_sensor_when_p0085_is_not_returned(self):
        assert await self._removed(self._coordinator(None), {self._SENSOR}) == set()

    @pytest.mark.asyncio
    async def test_leaves_dhw_charging_pump_alone(self):
        assert await self._removed(self._coordinator(1), {self._CHARGING}) == set()

    @pytest.mark.asyncio
    async def test_nothing_to_remove_when_the_sensor_is_not_registered(self):
        assert await self._removed(self._coordinator(1), set()) == set()


# ===========================================================================
# NEWLY_GATED_ENTITIES
# ===========================================================================

_LIN_CALCULATIONS = {
    "ID_WEB_LIN_HD": 0.0,
    "ID_WEB_LIN_ND": 0.0,
    "ID_WEB_LIN_ANSAUG_VERDICHTER": 0.0,
    "ID_WEB_LIN_ANSAUG_VERDAMPFER": 0.0,
    "ID_WEB_LIN_VDH": 0.0,
    "ID_WEB_LIN_UH": 0.0,
    "ID_WEB_LIN_UH_Soll": 0.0,
    "ID_WEB_LIN_VDH_out": False,
}
_LIN_UNIQUE_IDS = {
    "sensor.luxtronik2_high_pressure",
    "sensor.luxtronik2_low_pressure",
    "sensor.luxtronik2_suction_compressor_temperature",
    "sensor.luxtronik2_suction_evaporator_temperature",
    "sensor.luxtronik2_compressor_heating_temperature",
    "sensor.luxtronik2_overheating_temperature",
    "sensor.luxtronik2_overheating_target_temperature",
    "binary_sensor.luxtronik2_compressor_heater",
}
_COMPRESSOR_HEATER_UNIQUE_IDS = {
    "sensor.luxtronik2_compressor_heating_temperature",
    "binary_sensor.luxtronik2_compressor_heater",
}
_COMPRESSOR2_UNIQUE_IDS = {
    "sensor.luxtronik2_compressor2_operation_hours",
    "sensor.luxtronik2_compressor2_impulses",
    "binary_sensor.luxtronik2_compressor2",
}
_CHARGING_PUMP_UNIQUE_ID = "binary_sensor.luxtronik2_dhw_charging_pump"
_HEAT_SOURCE_INPUT_UNIQUE_ID = "sensor.luxtronik2_heat_source_input_temperature"
_EXTERNAL_RETURN_UNIQUE_ID = "sensor.luxtronik2_flow_out_temperature_external"
_ENERGY_INPUT_UNIQUE_IDS = {
    "sensor.luxtronik2_heat_energy_input",
    "sensor.luxtronik2_dhw_energy_input",
}
_HEAT_AMOUNT_UNIQUE_IDS = {
    "sensor.luxtronik2_heat_amount_heating",
    "sensor.luxtronik2_dhw_heat_amount",
    "sensor.luxtronik2_heat_amount_counter",
}
_MAX_IO_UNIQUE_IDS = {
    "sensor.luxtronik2_pump_flow_delta_target",
    "sensor.luxtronik2_pump_flow_delta",
    "sensor.luxtronik2_circulation_pump_pwm",
    "sensor.luxtronik2_circulation_pump_delta_target",
    "sensor.luxtronik2_circulation_pump_delta",
}
_PUMP_PWM_UNIQUE_ID = "sensor.luxtronik2_pump_pwm"
_HUP_PWM_UNIQUE_ID = "sensor.luxtronik2_circulation_pump_pwm"
_NEWLY_GATED_UNIQUE_IDS = (
    _LIN_UNIQUE_IDS
    | _COMPRESSOR2_UNIQUE_IDS
    | _ENERGY_INPUT_UNIQUE_IDS
    | _HEAT_AMOUNT_UNIQUE_IDS
    | _MAX_IO_UNIQUE_IDS
    | {_CHARGING_PUMP_UNIQUE_ID, _HEAT_SOURCE_INPUT_UNIQUE_ID, _PUMP_PWM_UNIQUE_ID}
    | {_EXTERNAL_RETURN_UNIQUE_ID}
)


def _rule_coordinator(parameters=None, calculations=None) -> LuxtronikCoordinator:
    client = MagicMock()
    data = make_coordinator_data(
        parameters=parameters or {}, calculations=calculations or {}
    )
    client.parameters = data.parameters
    client.calculations = data.calculations
    client.visibilities = data.visibilities
    with patch("homeassistant.helpers.frame.report_usage"):
        coord = LuxtronikCoordinator(
            hass=MagicMock(),
            client=client,
            config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
        )
    coord.data = data
    return coord


def _applied(coord, rule, registered, disabled=None) -> MagicMock:
    """Run one rule against a registry where every unique id is its entity id."""
    ent_reg = _fake_registry({uid: uid for uid in registered}, disabled)
    with patch(_ENTITY_REGISTRY, return_value=ent_reg):
        async_remove_stale_entities(MagicMock(), _mock_entry(), coord, (rule,))
    return ent_reg


def _removed_by(coord, rule, registered) -> set[str]:
    ent_reg = _applied(coord, rule, registered)
    return {c.args[0] for c in ent_reg.async_remove.call_args_list}


class TestNewlyGatedEntities:
    """Entities a visibility flag used to leave disabled now have a gate;
    where it reads no, their registry entries go (2026.12)."""

    def test_removes_compressor2_on_a_single_compressor_unit(self):
        coord = _rule_coordinator(
            calculations={
                "ID_WEB_Zaehler_BetrZeitVD2": 0,
                "ID_WEB_Zaehler_BetrZeitImpVD2": 0,
            }
        )
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _COMPRESSOR2_UNIQUE_IDS)
            == _COMPRESSOR2_UNIQUE_IDS
        )

    def test_keeps_compressor2_on_a_two_compressor_unit_that_is_no_twin(self):
        """The L2A407 reads P1010 = 0 with compressor 2 counting (#957)."""
        coord = _rule_coordinator(
            parameters={"ID_Einst_isTwin": 0},
            calculations={
                "ID_WEB_Zaehler_BetrZeitVD2": 71133311,
                "ID_WEB_Zaehler_BetrZeitImpVD2": 20561,
            },
        )
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _COMPRESSOR2_UNIQUE_IDS) == set()
        )

    def test_removes_the_charging_pump_on_a_circulation_unit(self):
        coord = _rule_coordinator(parameters={"ID_Einst_BWZIP_akt": 0})
        assert _removed_by(coord, NEWLY_GATED_ENTITIES, {_CHARGING_PUMP_UNIQUE_ID}) == {
            _CHARGING_PUMP_UNIQUE_ID
        }

    def test_removes_the_lin_group_on_a_series_1_unit(self):
        coord = _rule_coordinator(calculations=_LIN_CALCULATIONS)
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _LIN_UNIQUE_IDS) == _LIN_UNIQUE_IDS
        )

    def test_keeps_the_lin_group_with_a_pressure_reading(self):
        coord = _rule_coordinator(
            calculations={
                **_LIN_CALCULATIONS,
                "ID_WEB_LIN_HD": 8.9,
                "ID_WEB_LIN_VDH": 22.0,
            }
        )
        assert _removed_by(coord, NEWLY_GATED_ENTITIES, _LIN_UNIQUE_IDS) == set()

    @pytest.mark.parametrize(
        "low_pressure",
        [
            pytest.param({"ID_WEB_LIN_ND": 2.1}, id="low_pressure_reads"),
            pytest.param({}, id="low_pressure_missing"),
        ],
    )
    def test_keeps_the_lin_group_on_high_pressure_alone(self, low_pressure):
        """High pressure is a live reading: a sensor fault can make it 0.0.
        Only the series 1 signature, low pressure at 0.0 too, removes."""
        calculations = {
            k: v for k, v in _LIN_CALCULATIONS.items() if k != "ID_WEB_LIN_ND"
        } | {"ID_WEB_LIN_VDH": 22.0}
        coord = _rule_coordinator(calculations={**calculations, **low_pressure})
        assert _removed_by(coord, NEWLY_GATED_ENTITIES, _LIN_UNIQUE_IDS) == set()

    @pytest.mark.parametrize(
        ("heater_on", "removed"),
        [
            pytest.param(False, _COMPRESSOR_HEATER_UNIQUE_IDS, id="no_sensor"),
            # A compressor really at 0.0 degrees has its heater running.
            pytest.param(True, set(), id="freezing"),
        ],
    )
    def test_removes_the_compressor_heater_without_a_sensor(self, heater_on, removed):
        coord = _rule_coordinator(
            calculations={
                **_LIN_CALCULATIONS,
                "ID_WEB_LIN_HD": 11.3,
                "ID_WEB_LIN_ND": 9.7,
                "ID_WEB_LIN_VDH_out": heater_on,
            }
        )
        assert _removed_by(coord, NEWLY_GATED_ENTITIES, _LIN_UNIQUE_IDS) == removed

    def test_removes_heat_source_input_without_a_sensor(self):
        coord = _rule_coordinator(calculations={"ID_WEB_Temperatur_TWE": -50.0})
        assert _removed_by(
            coord, NEWLY_GATED_ENTITIES, {_HEAT_SOURCE_INPUT_UNIQUE_ID}
        ) == {_HEAT_SOURCE_INPUT_UNIQUE_ID}

    @pytest.mark.parametrize(
        ("reading", "removed"),
        [
            pytest.param(5.0, {_EXTERNAL_RETURN_UNIQUE_ID}, id="no_sensor"),
            pytest.param(27.6, set(), id="connected"),
        ],
    )
    def test_removes_the_external_return_without_a_sensor(self, reading, removed):
        coord = _rule_coordinator(calculations={"ID_WEB_Temperatur_TRL_ext": reading})
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, {_EXTERNAL_RETURN_UNIQUE_ID})
            == removed
        )

    def test_removes_the_energy_input_that_never_counted(self):
        coord = _rule_coordinator(
            parameters={"HEAT_ENERGY_INPUT": 0.0, "DHW_ENERGY_INPUT": 0.0}
        )
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _ENERGY_INPUT_UNIQUE_IDS)
            == _ENERGY_INPUT_UNIQUE_IDS
        )

    def test_keeps_the_energy_input_that_counts(self):
        coord = _rule_coordinator(
            parameters={"HEAT_ENERGY_INPUT": 812.4, "DHW_ENERGY_INPUT": 230.1}
        )
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _ENERGY_INPUT_UNIQUE_IDS) == set()
        )

    @pytest.mark.parametrize(
        ("firmware", "heating", "dhw", "removed"),
        [
            pytest.param("V1.90.0", 0.0, 0.0, _HEAT_AMOUNT_UNIQUE_IDS, id="no_meter"),
            pytest.param("V1.90.0", 145456.1, 0.0, set(), id="meter"),
            # The hot water count proves the meter.
            pytest.param("V1.90.0", 0.0, 213.3, set(), id="meter_only_dhw_yet"),
            pytest.param("V3.92.1", 0.0, 0.0, set(), id="new_series_3"),
            pytest.param("invalid", 0.0, 0.0, set(), id="unreadable_firmware"),
        ],
    )
    def test_removes_the_heat_amounts_of_series_1_without_a_meter(
        self, firmware, heating, dhw, removed
    ):
        coord = _rule_coordinator(
            calculations={
                "ID_WEB_SoftStand": firmware,
                "ID_WEB_WMZ_Heizung": heating,
                "ID_WEB_WMZ_Brauchwasser": dhw,
                "ID_WEB_WMZ_Seit": 0.0,
            }
        )
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _HEAT_AMOUNT_UNIQUE_IDS) == removed
        )

    @pytest.mark.parametrize(
        ("firmware", "medium", "model", "removed"),
        [
            pytest.param("V3.92.3", 2, "LP5V", _MAX_IO_UNIQUE_IDS, id="air"),
            pytest.param("V3.92.3", 0, "SP6V", _MAX_IO_UNIQUE_IDS, id="newer_brine"),
            pytest.param("V3.92.3", 0, "MSW4-16", set(), id="max_io"),
            pytest.param(
                "V2.89.0",
                2,
                "LD5",
                _MAX_IO_UNIQUE_IDS | {_PUMP_PWM_UNIQUE_ID},
                id="series_2_air",
            ),
        ],
    )
    def test_removes_the_pump_sensors_the_board_does_not_fill(
        self, firmware, medium, model, removed
    ):
        """Pump PWM (C0183) reads on both series 3 boards, so it stays there."""
        coord = _rule_coordinator(
            parameters={"ID_Einst_Medium_Waermequelle": medium},
            calculations={"ID_WEB_SoftStand": firmware, "ID_WEB_Code_WP_akt": model},
        )
        registered = _MAX_IO_UNIQUE_IDS | {_PUMP_PWM_UNIQUE_ID}
        assert _removed_by(coord, NEWLY_GATED_ENTITIES, registered) == removed

    def test_keeps_entries_when_the_gate_register_is_missing(self):
        """Only a returned "no" counts: a Buderus B1.52 returns no LIN
        calculations, and a short read may miss P0085 or P1010."""
        coord = _rule_coordinator()
        assert (
            _removed_by(coord, NEWLY_GATED_ENTITIES, _NEWLY_GATED_UNIQUE_IDS) == set()
        )


# ===========================================================================
# SOUGHT_ENTITIES_ENABLED
# ===========================================================================

_SOUGHT_UNIQUE_IDS = {
    "sensor.luxtronik2_heat_source_input_temperature",
    "sensor.luxtronik2_heat_source_output_temperature",
    "sensor.luxtronik2_current_power_consumption",
    "sensor.luxtronik2_current_heat_output",
    _EXTERNAL_RETURN_UNIQUE_ID,
}


class TestSoughtEntitiesEnabled:
    """Users went looking for these (#895); a new default only reaches new
    registrations, so existing installs get them enabled once."""

    def test_enables_exactly_the_sought_sensors(self):
        other = "sensor.luxtronik2_compressor1_impulses"
        registered = _SOUGHT_UNIQUE_IDS | {other}
        ent_reg = _applied(
            _rule_coordinator(),
            SOUGHT_ENTITIES_ENABLED,
            registered,
            dict.fromkeys(registered, RegistryEntryDisabler.INTEGRATION),
        )
        enabled = {c.args[0] for c in ent_reg.async_update_entity.call_args_list}
        assert enabled == _SOUGHT_UNIQUE_IDS

    @pytest.mark.parametrize(
        ("model", "enabled"),
        [
            ("SP6V", {_PUMP_PWM_UNIQUE_ID}),
            ("MSW4-16", {_HUP_PWM_UNIQUE_ID}),
            ("MSW 12", set()),
        ],
    )
    def test_enables_the_heating_pump_pwm_only(self, model, enabled):
        """On the MSW pump_pwm is the brine pump, which stays off, and a
        fixed-speed one may never fill the heating pump's (#965)."""
        coord = _rule_coordinator(
            parameters={"ID_Einst_Medium_Waermequelle": 0},
            calculations={
                "ID_WEB_SoftStand": "V3.92.3",
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_HZIO_PWM": 50,
                "HUP_PWM": 50,
            },
        )
        registered = {_PUMP_PWM_UNIQUE_ID, _HUP_PWM_UNIQUE_ID}
        ent_reg = _applied(
            coord,
            SOUGHT_ENTITIES_ENABLED,
            registered,
            dict.fromkeys(registered, RegistryEntryDisabler.INTEGRATION),
        )
        assert {
            c.args[0] for c in ent_reg.async_update_entity.call_args_list
        } == enabled


# ===========================================================================
# UNSUPPORTED_ENTITIES
# ===========================================================================

# The leftovers reported on an LD7 (V2.89.0), whose parameter block ends at
# 1156 (#880). The entity ids are the unique ids.
_POWER_LIMIT_UNIQUE_IDS = {
    "number.luxtronik2_electrical_power_limitation_value",
    "switch.luxtronik2_electrical_power_limitation_switch",
    "switch.luxtronik2_thermal_power_limitation_switch",
    "number.luxtronik2_thermal_power_limitation_heating",
    "number.luxtronik2_thermal_power_limitation_water",
    "number.luxtronik2_thermal_power_limitation_cooling",
}
_SILENT_MODE_UNIQUE_ID = "switch.luxtronik2_silent_mode"
_KEPT_UNIQUE_ID = "switch.luxtronik2_heating"


@pytest.mark.parametrize(
    ("model", "removed"),
    [
        pytest.param(
            "MSW4-16",
            {
                "binary_sensor.luxtronik2_defrost_valve",
                "sensor.luxtronik2_suction_evaporator_temperature",
            },
            id="brine",
        ),
        pytest.param("LD9V", set(), id="air"),
        pytest.param(None, set(), id="unknown_model"),
    ],
)
def test_refrigerant_circuit_leftovers_go_by_model(model, removed):
    calculations = {"ID_WEB_SoftStand": "V3.92.3"}
    if model is not None:
        calculations["ID_WEB_Code_WP_akt"] = model
    coord = _rule_coordinator(calculations=calculations)
    registered = {
        "binary_sensor.luxtronik2_defrost_valve",
        "sensor.luxtronik2_suction_evaporator_temperature",
    }
    assert _removed_by(coord, UNSUPPORTED_ENTITIES, registered) == removed


class TestRemoveUnsupportedEntities:
    """Entities a heat pump can never have go from the registry (#880).

    Before 2026.08.11 the power and thermal output limitation entities were
    created on every unit, also where the controller's parameter block ends
    before their registers; Silent Mode is air-inverter only. Their entries
    would sit on "unavailable" for good.
    """

    _POWER_LIMIT_PARAMETERS = (
        "POWER_LIMIT_SWITCH",
        "ELECTRICAL_POWER_LIMIT_VALUE",
        "THERMAL_POWER_LIMIT_SWITCH",
        "THERMAL_POWER_LIMIT_HEATING",
        "THERMAL_POWER_LIMIT_WATER",
        "THERMAL_POWER_LIMIT_COOLING",
    )

    @pytest.fixture(autouse=True)
    def _tiny_upstream_range(self, monkeypatch):
        # FakeSensorGroup indexes by insertion order: with upstream ending at
        # index 1, the power limitation registers added after it are the only
        # ones a short block can leave out.
        monkeypatch.setattr(
            "custom_components.luxtronik2.common.UPSTREAM_MAX_DEFINED_INDEX",
            {"parameters": 1, "calculations": 1, "visibilities": 1},
        )

    @classmethod
    def _coordinator(
        cls, model, *, short_block=True, record_count=True, firmware="V3.92.3"
    ):
        parameters = {
            "ID_Ba_Hz_akt": "Automatic",
            "SILENT_MODE": "off",
            **dict.fromkeys(cls._POWER_LIMIT_PARAMETERS, 0),
            "ID_Einst_P155_PumpHeat_Max": 0,
            "ID_Einst_P155_PumpHeatCtrl": 0,
        }
        calculations = {"ID_WEB_SoftStand": firmware}
        if model is not None:
            calculations["ID_WEB_Code_WP_akt"] = model
        count = 2 if short_block else len(parameters)
        hass = MagicMock()
        client = MagicMock()
        data = make_coordinator_data(
            parameters=parameters,
            calculations=calculations,
            parameters_parsed_count=count if record_count else None,
        )
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=hass,
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )
        coord.data = data
        return coord

    @staticmethod
    async def _removed(coord, registered) -> set[str]:

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (UNSUPPORTED_ENTITIES,)
            )
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    _REGISTERED = _POWER_LIMIT_UNIQUE_IDS | {_SILENT_MODE_UNIQUE_ID, _KEPT_UNIQUE_ID}

    @pytest.mark.asyncio
    async def test_removes_the_reported_ld7_leftovers(self):
        coord = self._coordinator("LD7")
        assert await self._removed(coord, self._REGISTERED) == (
            _POWER_LIMIT_UNIQUE_IDS | {_SILENT_MODE_UNIQUE_ID}
        )

    @pytest.mark.asyncio
    async def test_keeps_everything_on_a_full_block_air_inverter(self):
        coord = self._coordinator("LP8V", short_block=False)
        assert await self._removed(coord, self._REGISTERED) == set()

    _SERIES_3_AND_4_ONLY = {
        "number.luxtronik2_electrical_power_limitation_value",
        "switch.luxtronik2_electrical_power_limitation_switch",
        "number.luxtronik2_heating_maximum_circulation_pump_speed",
        "switch.luxtronik2_pump_heat_control",
    }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("firmware", ["V2.90.1", "V1.90.1", "B1.52"])
    async def test_removes_what_series_1_and_2_never_use(self, firmware):
        # A V1.90.x/V2.90.x unit returns every register; the generation rules
        # out the power limit and the P155 pump settings.
        coord = self._coordinator("LD5", short_block=False, firmware=firmware)
        registered = self._SERIES_3_AND_4_ONLY | {_KEPT_UNIQUE_ID}
        assert await self._removed(coord, registered) == self._SERIES_3_AND_4_ONLY

    @pytest.mark.asyncio
    async def test_keeps_series_3_settings_without_a_readable_firmware(self):
        coord = self._coordinator("LD5", short_block=False, firmware="invalid")
        registered = self._SERIES_3_AND_4_ONLY | {_KEPT_UNIQUE_ID}
        assert await self._removed(coord, registered) == set()

    @pytest.mark.parametrize(
        ("model", "firmware", "removed"),
        [
            ("MSW4-16", "V3.92.3", set()),
            ("LD7", "V4.81.3", set()),
            # Its pump control uses a fixed 100 % instead of the setting.
            (
                "LP8V",
                "V3.92.3",
                {"number.luxtronik2_heating_maximum_circulation_pump_speed"},
            ),
        ],
    )
    @pytest.mark.asyncio
    async def test_settings_on_series_3_and_4(self, model, firmware, removed):
        coord = self._coordinator(model, short_block=False, firmware=firmware)
        registered = self._SERIES_3_AND_4_ONLY | {_KEPT_UNIQUE_ID}
        assert await self._removed(coord, registered) == removed

    @pytest.mark.asyncio
    async def test_keeps_everything_without_evidence(self):
        # Removing drops the user's name, area and labels: an unknown block
        # length or model is no reason to.
        coord = self._coordinator(None, record_count=False)
        assert await self._removed(coord, self._REGISTERED) == set()

    @pytest.mark.asyncio
    async def test_keeps_a_key_whose_other_description_is_in_the_block(self):
        # Two descriptions of one key (the dhw_target_temperature shape): one
        # past the block, one inside it. The entity may still come from the
        # second, so its entry stays.
        from custom_components.luxtronik2.const import LuxParameter as LP
        from custom_components.luxtronik2.model import LuxtronikSwitchDescription

        coord = self._coordinator("LD7")
        split = [
            LuxtronikSwitchDescription(
                key=SK.HEATING, luxtronik_key=LP.P1158_POWER_LIMIT_SWITCH
            ),
            LuxtronikSwitchDescription(
                key=SK.HEATING, luxtronik_key=LP.P0003_MODE_HEATING
            ),
        ]
        with patch("custom_components.luxtronik2.registry_cleanup.SWITCHES", split):
            assert await self._removed(coord, {_KEPT_UNIQUE_ID}) == set()
            del split[1]
            assert await self._removed(coord, {_KEPT_UNIQUE_ID}) == {_KEPT_UNIQUE_ID}

    @pytest.mark.asyncio
    async def test_logs_why(self, caplog):
        coord = self._coordinator("LD7")
        caplog.clear()
        with caplog.at_level("INFO", logger="custom_components.luxtronik2"):
            await self._removed(
                coord,
                {
                    _SILENT_MODE_UNIQUE_ID,
                    "switch.luxtronik2_thermal_power_limitation_switch",
                },
            )
        assert sorted(r.getMessage() for r in caplog.records) == [
            f"Removed {_SILENT_MODE_UNIQUE_ID} - this heat pump model does not "
            "support it",
            "Removed switch.luxtronik2_thermal_power_limitation_switch - this "
            "controller does not provide its register",
        ]


# ===========================================================================
# UNDETECTED_SOLAR
# ===========================================================================


class TestRemoveUndetectedSolarEntities:
    """Phantom solar entities are removed once solar is no longer detected (#820).

    Until 2026.10 the solar heuristic fired on 19 of the 33 heat pumps in the
    diagnostics corpus. With the heuristic fixed those entities are no longer
    created, but their registry entries would linger as "no longer provided".
    The DHW device they left empty is `devices.async_remove_empty_dhw_device`.
    """

    _SOLAR_UNIQUE_IDS = {
        ("binary_sensor", "binary_sensor.luxtronik2_solar_pump"),
        ("number", "number.luxtronik2_solar_pump_on_difference_temperature"),
        ("number", "number.luxtronik2_solar_pump_off_difference_temperature"),
        (
            "number",
            "number.luxtronik2_solar_pump_off_max_difference_temperature_boiler",
        ),
        ("number", "number.luxtronik2_solar_pump_max_temperature_collector"),
        ("sensor", "sensor.luxtronik2_solar_collector_temperature"),
        ("sensor", "sensor.luxtronik2_solar_buffer_temperature"),
        ("sensor", "sensor.luxtronik2_operation_hours_solar"),
    }

    @staticmethod
    def _coordinator(*, has_solar, has_domestic_water):
        coord = MagicMock()
        coord.has_solar = has_solar
        # P0882 returned: only the detection decides (see the coordinator).
        coord.solar_ruled_out = not has_solar
        coord.has_domestic_water = has_domestic_water
        coord.device_identifiers.side_effect = lambda key: (
            {(DOMAIN, "dhw")} if key is DeviceKey.domestic_water else set()
        )
        return coord

    @staticmethod
    def _registries(registered, remaining_on_device=()):
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        dev_reg = MagicMock()
        dev_reg.async_get_device_by_identifier.return_value = MagicMock(
            id="dhw_device_id"
        )
        return ent_reg, dev_reg, list(remaining_on_device)

    async def _run(self, coord, ent_reg, dev_reg, remaining):
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (UNDETECTED_SOLAR,)
            )

    @pytest.mark.asyncio
    async def test_removes_every_registered_solar_entity(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=True)
        registered = {
            "sensor.luxtronik2_solar_buffer_temperature",
            "binary_sensor.luxtronik2_solar_pump",
        }
        ent_reg, dev_reg, remaining = self._registries(registered)

        await self._run(coord, ent_reg, dev_reg, remaining)

        looked_up = {
            (c.args[0], c.args[2]) for c in ent_reg.async_get_entity_id.call_args_list
        }
        assert looked_up == self._SOLAR_UNIQUE_IDS
        assert all(
            c.args[1] == DOMAIN for c in ent_reg.async_get_entity_id.call_args_list
        )
        removed = {c.args[0] for c in ent_reg.async_remove.call_args_list}
        assert removed == registered

    @pytest.mark.asyncio
    async def test_keeps_everything_when_solar_is_detected(self):
        coord = self._coordinator(has_solar=True, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(
            {"sensor.luxtronik2_solar_buffer_temperature"}
        )

        await self._run(coord, ent_reg, dev_reg, remaining)

        ent_reg.async_remove.assert_not_called()


class TestRemoveReplacedCompressorFrequency:
    """2026.11.15 created the Hz compressor sensor on every inverter; air
    inverters now get the rpm one instead, so their Hz entity is removed rather
    than left as "no longer provided" (#863). Runs on real gates, so the
    removal can only happen where the rpm replacement is created."""

    _UNIQUE_ID = "sensor.luxtronik2_pump_frequency"

    @pytest.mark.parametrize(
        ("model", "max_frequency", "medium", "removed"),
        [
            # Air inverter (LD9V, #863): the rpm sensor replaces it.
            ("LD9V", 105, 2, True),
            # Brine inverter: keeps its Hz sensor.
            ("MSW2-9S", 118, 0, False),
            # Fixed-speed unit: no replacement, so nothing is touched.
            ("LD5", 0, 2, False),
        ],
    )
    @pytest.mark.asyncio
    async def test_removes_only_where_the_rpm_sensor_replaces_it(
        self, model, max_frequency, medium, removed
    ):
        from conftest import make_coordinator

        coord = make_coordinator(
            calculations={
                "ID_WEB_Freq_VD": 0,
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_Freq_VD_Max": max_frequency,
            },
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            "sensor.heat_pump_compressor_frequency" if uid == self._UNIQUE_ID else None
        )

        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (REPLACED_COMPRESSOR_FREQUENCY,)
            )

        if removed:
            ent_reg.async_get_entity_id.assert_called_once_with(
                "sensor", DOMAIN, self._UNIQUE_ID
            )
            ent_reg.async_remove.assert_called_once_with(
                "sensor.heat_pump_compressor_frequency"
            )
        else:
            ent_reg.async_remove.assert_not_called()

    @pytest.mark.asyncio
    async def test_nothing_to_remove_when_never_registered(self):
        from conftest import make_coordinator

        coord = make_coordinator(
            calculations={"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 105},
            parameters={"ID_Einst_Medium_Waermequelle": 2},
        )
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None

        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (REPLACED_COMPRESSOR_FREQUENCY,)
            )

        ent_reg.async_remove.assert_not_called()


class TestRemoveDisabledGroupEntities:
    """A group switched off in the options dialog loses its registry
    entries at setup (#880), so they don't linger as "no longer provided"."""

    @staticmethod
    def _all_unique_ids() -> set[str]:
        from custom_components.luxtronik2.date_entities_predefined import (
            CALENDAR_ENTITIES,
        )
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        return {f"text.{DOMAIN}_{d.key}" for d in TIMER_SCHEDULE_ENTITIES} | {
            f"date.{DOMAIN}_{d.key}" for d in CALENDAR_ENTITIES
        }

    @staticmethod
    async def _removed(options, registered) -> set[str]:
        entry = _mock_entry()
        entry.options = options
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), entry, MagicMock(), (DISABLED_ENTITY_GROUPS,)
            )
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    @pytest.mark.asyncio
    async def test_remover_drops_entities_of_disabled_groups(self):
        from custom_components.luxtronik2.const import CONF_DISABLED_ENTITY_GROUPS
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        removed = await self._removed(
            {CONF_DISABLED_ENTITY_GROUPS: ["schedules_dhw", "away_heating"]},
            self._all_unique_ids(),
        )
        dhw_schedules = {
            f"text.{DOMAIN}_{d.key}"
            for d in TIMER_SCHEDULE_ENTITIES
            if d.device_key is DeviceKey.domestic_water
        }
        assert dhw_schedules
        assert removed == dhw_schedules | {
            f"date.{DOMAIN}_{SK.AWAY_HEATING_STARTDATE}",
            f"date.{DOMAIN}_{SK.AWAY_HEATING_ENDDATE}",
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("options", [{}, {"disabled_entity_groups": []}])
    async def test_remover_keeps_entities_of_enabled_groups(self, options):
        """Nothing switched off - entries saved before this release too, and
        a group ticked again - keeps every entry."""
        assert await self._removed(options, self._all_unique_ids()) == set()


class TestRemoveUnsupportedFanSpeed:
    """2026.11.18 created the rpm fan sensor on every air inverter. On an LD9V
    the register is the fan's control signal in volts, which now has its own
    sensor, so the rpm entity is removed there (#874): both `fan_speed`
    descriptions fail their model condition. Every other air inverter keeps
    it, because one of the two still holds - the cleanup decides per key."""

    _UNIQUE_ID = "sensor.luxtronik2_fan_speed"

    @pytest.mark.parametrize(
        ("model", "removed"),
        [
            ("LD9V", True),
            # rpm, enabled (LP11V) or disabled (LW SEC): the entity stays.
            ("LP11V", False),
            ("LW SEC", False),
            # Unknown model code: no evidence, so nothing is touched.
            (None, False),
        ],
    )
    @pytest.mark.asyncio
    async def test_removes_only_where_no_fan_speed_description_applies(
        self, model, removed
    ):
        from conftest import make_coordinator

        coord = make_coordinator(
            calculations={
                "ID_WEB_HZIO_VEN": 59,
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_Freq_VD_Max": 105,
            },
            parameters={"ID_Einst_Medium_Waermequelle": 2},
        )
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            "sensor.heat_pump_fan_speed" if uid == self._UNIQUE_ID else None
        )

        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (UNSUPPORTED_ENTITIES,)
            )

        if removed:
            ent_reg.async_remove.assert_called_once_with("sensor.heat_pump_fan_speed")
        else:
            ent_reg.async_remove.assert_not_called()


class TestRemoveSurplusSpeedSensors:
    """The air inverters' speed sensors on a unit that had them while its
    model code was unknown."""

    @pytest.mark.parametrize(
        ("model", "medium", "removed"),
        [
            pytest.param("E-LD9", 2, True, id="air_fixed_speed"),
            pytest.param("MSW2-9S", 0, True, id="brine_inverter"),
            pytest.param("MSW 10", 0, True, id="brine_fixed_speed"),
            # Idle, C0238 reads 0: no evidence that it is no inverter.
            pytest.param("LW SEC", 2, False, id="idle_air_inverter"),
            pytest.param(None, 2, False, id="still_unknown"),
        ],
    )
    @pytest.mark.asyncio
    async def test_removed_once_the_model_is_known(self, model, medium, removed):
        from conftest import make_coordinator

        coord = make_coordinator(
            calculations={"ID_WEB_Code_WP_akt": model, "ID_WEB_Freq_VD_Max": 0},
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        speeds = {
            f"sensor.luxtronik2_{key}" for key in ("fan_speed", "compressor_speed")
        }
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in speeds else None
        )

        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (UNSUPPORTED_ENTITIES,)
            )

        gone = {c.args[0] for c in ent_reg.async_remove.call_args_list}
        assert gone == (speeds if removed else set())


class TestRemoveUnsupportedSchedules:
    """A unit gets the silent mode schedules while its model code is unknown;
    once the code is added and rules them out, their entries go too (#983)."""

    @pytest.mark.parametrize(
        ("model", "removed"),
        [("E-LD9", True), ("LP8V", False), (None, False)],
    )
    @pytest.mark.asyncio
    async def test_removes_once_the_model_rules_them_out(self, model, removed):
        from conftest import make_coordinator

        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": model})
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid.startswith("text.") else None
        )

        with patch(_ENTITY_REGISTRY, return_value=ent_reg):
            async_remove_stale_entities(
                MagicMock(), _mock_entry(), coord, (UNSUPPORTED_ENTITIES,)
            )

        gone = {c.args[0] for c in ent_reg.async_remove.call_args_list}
        assert len(gone) == (10 if removed else 0)
        assert all("timer_silent_mode_schedule_" in uid for uid in gone)


# ===========================================================================
# Retirement
# ===========================================================================

_MANIFEST = Path(__file__).resolve().parent.parent / (
    "custom_components/luxtronik2/manifest.json"
)


class RetirementDue(UserWarning):
    """A one-off cleanup or migration step is old enough to reconsider."""


def _manifest_version() -> str:
    return json.loads(_MANIFEST.read_text(encoding="utf-8"))["version"]


# How far past the manifest version a rule's `added_in` may lie: a rule added
# on a branch names the release it will ship in, before that release is cut.
_UPCOMING_RELEASE_WINDOW = timedelta(days=90)


def _plausible_added_in(added_in: str, current: str) -> bool:
    return release_date(added_in) <= release_date(current) + _UPCOMING_RELEASE_WINDOW


def _flag_due(
    rules: Iterable[CleanupRule], migrations: Mapping[int, str], current: str
) -> None:
    """Warn - never fail - about everything that is due for retirement."""
    due = [
        (f"Cleanup rule {rule.name}", rule.added_in)
        for rule in rules
        if rule.lifetime is Lifetime.ONE_OFF and retirement_due(rule.added_in, current)
    ] + [
        (f"Migration step to version {version}", added_in)
        for version, added_in in migrations.items()
        if retirement_due(added_in, current)
    ]
    for what, added_in in due:
        warnings.warn(
            RetirementDue(
                f"{what} dates from {added_in}, 2 years or more before "
                f"{current}: check "
                "https://analytics.home-assistant.io/custom_integrations.json "
                f"(key luxtronik2) for installs on releases older than {added_in}, "
                "then retire or keep it"
            ),
            stacklevel=2,
        )


class TestRetirement:
    def test_release_date_accepts_unpadded_parts(self):
        assert release_date("2024.9.30") == date(2024, 9, 30)
        assert release_date("2025.10.1") == date(2025, 10, 1)
        assert release_date("2025.10.1-beta") == date(2025, 10, 1)

    def test_retirement_due_on_the_two_year_boundary(self):
        assert retirement_due("2026.11.18", "2028.11.18") is True
        assert retirement_due("2026.11.18", "2028.11.17") is False

    def test_retirement_due_from_a_leap_day_release(self):
        """A 29 February release has no anniversary; due from 1 March."""
        assert retirement_due("2028.02.29", "2030.02.28") is False
        assert retirement_due("2028.02.29", "2030.03.01") is True

    def test_rule_names_are_unique(self):
        names = [rule.name for rule in CLEANUP_RULES]
        assert len(names) == len(set(names))

    def test_a_rule_for_the_upcoming_release_is_accepted(self):
        """A rule added on a branch names the release it will ship in, which
        is after the manifest version until that release is cut."""
        assert _plausible_added_in("2026.12.20", "2026.12.06") is True
        assert _plausible_added_in("2062.12.06", "2026.12.06") is False

    def test_every_rule_dates_from_a_plausible_release(self):
        current = _manifest_version()
        assert all(
            _plausible_added_in(rule.added_in, current) for rule in CLEANUP_RULES
        )

    def test_every_migration_step_has_a_release(self):
        assert set(MIGRATION_ADDED_IN) == set(
            range(_MIN_MIGRATABLE_VERSION + 1, CONFIG_ENTRY_VERSION + 1)
        )

    def test_flag_one_off_rules_and_migration_steps_due_for_retirement(self):
        _flag_due(CLEANUP_RULES, MIGRATION_ADDED_IN, _manifest_version())

    def test_flag_warns_for_an_old_rule(self):
        old = CleanupRule(
            name="old",
            issue=None,
            added_in="2020.01.01",
            lifetime=Lifetime.ONE_OFF,
            candidates=lambda _ctx: (),
        )
        with pytest.warns(RetirementDue, match="analytics"):
            _flag_due((old,), {}, _manifest_version())

    def test_flag_skips_permanent_rules(self, recwarn):
        old = CleanupRule(
            name="old",
            issue=None,
            added_in="2020.01.01",
            lifetime=Lifetime.PERMANENT,
            candidates=lambda _ctx: (),
        )
        _flag_due((old,), {}, _manifest_version())
        assert not [w for w in recwarn if issubclass(w.category, RetirementDue)]

    def test_flag_warns_for_an_old_migration_step(self):
        with pytest.warns(RetirementDue, match="Migration step to version 8"):
            _flag_due((), {8: "2020.01.01"}, _manifest_version())


# ===========================================================================
# AIR_SOURCE_FLOW_RATE
# ===========================================================================

_SOURCE_FLOW_UNIQUE_ID = "sensor.luxtronik2_heat_source_flow_rate"


@pytest.mark.parametrize(
    ("parameters", "removed"),
    [
        pytest.param({"ID_Einst_Medium_Waermequelle": 2}, True, id="air"),
        pytest.param({"ID_Einst_Medium_Waermequelle": 0}, False, id="brine"),
        pytest.param({}, False, id="medium_not_returned"),
    ],
)
def test_source_flow_rate_goes_on_air_units_only(parameters, removed):
    coord = _rule_coordinator(parameters=parameters)
    expected = {_SOURCE_FLOW_UNIQUE_ID} if removed else set()
    assert (
        _removed_by(coord, AIR_SOURCE_FLOW_RATE, {_SOURCE_FLOW_UNIQUE_ID}) == expected
    )


@pytest.mark.parametrize(
    ("parsed_count", "removed"),
    [
        pytest.param(2, True, id="firmware_before_3_92"),
        # C0272 is returned without a value: the estimate uses the same entry.
        pytest.param(3, False, id="estimated"),
    ],
)
def test_source_flow_rate_goes_where_the_block_ends_before_it(
    monkeypatch, parsed_count, removed
):
    # FakeSensorGroup indexes by insertion order, so C0272 is index 2 here.
    monkeypatch.setattr(
        "custom_components.luxtronik2.common.UPSTREAM_MAX_DEFINED_INDEX",
        {"parameters": 1, "calculations": 1, "visibilities": 1},
    )
    coord = _rule_coordinator(
        parameters={"ID_Einst_Medium_Waermequelle": 0},
        calculations={
            "ID_WEB_SoftStand": "V3.92.1",
            "ID_WEB_VD1out": True,
            "Durchfluss_WQ": LUX_NO_VALUE,
        },
    )
    setattr(coord.data.calculations, PARSED_COUNT_ATTR, parsed_count)
    expected = {_SOURCE_FLOW_UNIQUE_ID} if removed else set()
    assert (
        _removed_by(coord, UNSUPPORTED_ENTITIES, {_SOURCE_FLOW_UNIQUE_ID}) == expected
    )
