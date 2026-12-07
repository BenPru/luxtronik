"""Tests for custom_components.luxtronik2.registry_cleanup."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TIMEOUT, Platform

from custom_components.luxtronik2.const import (
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
)
from custom_components.luxtronik2.registry_cleanup import (
    EFFICIENCY_PUMP_PERCENTAGE_SENSORS,
    LEGACY_SMART_GRID_SWITCH,
    WITHDRAWN_VENTILATION_SCHEDULES,
    CleanupRule,
    Lifetime,
    Removal,
    async_remove_stale_entities,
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
    return entry


def _fake_registry(registered: dict[str, str]) -> MagicMock:
    """An entity registry holding `registered` (unique id -> entity id)."""
    ent_reg = MagicMock()
    ent_reg.async_get_entity_id.side_effect = lambda _platform, _domain, uid: (
        registered.get(uid)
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
