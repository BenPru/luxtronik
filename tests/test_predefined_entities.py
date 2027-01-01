"""Tests for predefined entity lists."""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import json
from pathlib import Path
import pkgutil
import re
from typing import Any
from unittest.mock import patch

from luxtronik.parameters import Parameters
from packaging.version import Version
import pytest

from conftest import make_coordinator
import custom_components.luxtronik2 as luxtronik2
from custom_components.luxtronik2 import gating, lux_overrides
from custom_components.luxtronik2.binary_sensor_entities_predefined import (
    BINARY_SENSORS,
)
from custom_components.luxtronik2.const import (
    CONF_CALCULATIONS,
    CONF_PARAMETERS,
    SILENT_MODE_MODELS,
    DeviceKey,
    LuxCalculation,
    LuxParameter,
    SensorKey,
)
from custom_components.luxtronik2.coordinator import LuxtronikCoordinator
from custom_components.luxtronik2.date_entities_predefined import CALENDAR_ENTITIES
from custom_components.luxtronik2.lux_overrides import UPSTREAM_MAX_DEFINED_INDEX
from custom_components.luxtronik2.model import (
    LuxtronikEntityDescription,
    PresenceRequirement,
    RegisterPresence,
    presence_requirements,
)
from custom_components.luxtronik2.number_entities_predefined import NUMBER_SENSORS
from custom_components.luxtronik2.sensor_entities_predefined import (
    SENSORS,
    SENSORS_COP,
    SENSORS_STATUS,
    SENSORS_SUM,
)
from custom_components.luxtronik2.switch_entities_predefined import (
    EVU2_MANUAL_SWITCH,
    SWITCHES,
)


def _is_luxtronik_description(item: object) -> bool:
    """Whether item is one of our entity descriptions.

    Deliberately not isinstance(): HA's `frozen_or_thawed=True` metaclass
    builds distinct frozen and thawed class objects, so the
    LuxtronikEntityDescription appearing in a description's MRO is a
    different object from the imported one and isinstance is always False.
    Matching on the MRO by name sidesteps that.
    """
    return any(
        base.__name__ == LuxtronikEntityDescription.__name__
        for base in type(item).__mro__
    )


def _all_descriptions() -> Iterator[LuxtronikEntityDescription]:
    """Yield every entity description defined anywhere in the package.

    Descriptions live in the *_entities_predefined modules for most
    platforms, but water_heater and climate declare theirs inline, so this
    walks every module rather than a fixed list of imports.
    """
    for module_info in pkgutil.iter_modules(luxtronik2.__path__):
        module = importlib.import_module(f"{luxtronik2.__name__}.{module_info.name}")
        for attr_name in dir(module):
            if attr_name.startswith("__"):
                continue
            value = getattr(module, attr_name)
            if isinstance(value, (list, tuple)):
                for item in value:
                    if _is_luxtronik_description(item):
                        yield item


class TestBinarySensorPredefined:
    def test_has_entries(self):
        assert len(BINARY_SENSORS) > 0

    def test_all_have_key(self):
        for bs in BINARY_SENSORS:
            assert bs.key is not None
            assert bs.luxtronik_key is not None

    def test_unique_keys(self):
        keys = [bs.key for bs in BINARY_SENSORS]
        assert len(keys) == len(set(keys))


class TestSwitchPredefined:
    def test_has_entries(self):
        assert len(SWITCHES) > 0

    def test_all_have_key(self):
        for sw in SWITCHES:
            assert sw.key is not None
            assert sw.luxtronik_key is not None

    def test_vent_zup_targets_parameter_679(self):
        """The ZUP venting switch drives ID_Einst_Entl_Typ_1 (P679).

        Only Typ_0 = HUP was known; Typ_1 = ZUP was inferred from the menu
        order and confirmed on hardware in discussion #802. The visibility
        flag ID_Visi_Enlt_ZUP reads 1 on every unit in the corpus, so it
        cannot gate anything - the switch is ungated and off by default.
        """
        from luxtronik.parameters import Parameters

        (zup,) = [sw for sw in SWITCHES if sw.key == SensorKey.PUMP_VENT_ZUP]
        assert zup.luxtronik_key == LuxParameter.P0679_VENTING_ZUP_ACTIVE
        assert Parameters().get(679).name == "ID_Einst_Entl_Typ_1"
        assert zup.luxtronik_key.value == "parameters.ID_Einst_Entl_Typ_1"
        assert zup.entity_registry_enabled_default is False
        assert zup.device_key == DeviceKey.heating


class TestEfficiencyPump:
    """P867/P868 hold a 3.5-10 V installer setting on series 1/2 (> 100) and a
    percentage on series 3 (<= 100). Both forms are writable numbers. The
    percentage form is disabled by default: it sets the pump flow, and on some
    series-3 units the controller rewrites P867 itself every ~2 h (#904).
    """

    _REGISTERS = (
        LuxParameter.P0867_EFFICIENCY_PUMP_NOMINAL,
        LuxParameter.P0868_EFFICIENCY_PUMP_MINIMAL,
    )

    def test_percentage_form_is_a_config_number_disabled_by_default(self):
        numbers = [
            d
            for d in NUMBER_SENSORS
            if d.luxtronik_key in self._REGISTERS
            and d.exists_when == ((d.luxtronik_key, "<= 100"),)
        ]
        assert {d.luxtronik_key for d in numbers} == set(self._REGISTERS)
        for number in numbers:
            assert number.native_unit_of_measurement == "%"
            assert number.entity_category == "config"
            assert number.entity_registry_enabled_default is False

    def test_voltage_and_percentage_gates_are_exclusive(self):
        for register in self._REGISTERS:
            gates = sorted(
                d.exists_when[0][1]
                for d in NUMBER_SENSORS
                if d.luxtronik_key == register
            )
            assert gates == ["<= 100", "> 100"]

    def test_no_percentage_sensor_beside_the_numbers(self):
        keys = {
            SensorKey.EFFICIENCY_PUMP_NOMINAL_PERCENTAGE,
            SensorKey.EFFICIENCY_PUMP_MINIMAL_PERCENTAGE,
        }
        assert not [d for d in SENSORS if d.key in keys]


class TestSensorPredefined:
    def test_has_entries(self):
        assert len(SENSORS) > 0

    def test_all_have_key(self):
        for s in SENSORS:
            assert s.key is not None
            assert s.luxtronik_key is not None

    def test_unique_keys(self):
        """A key is the entity's unique_id. Only fan_speed and pump_pwm (three
        descriptions each), compressor_speed, circulation_pump_pwm,
        heat_amount_flow_rate and the three heat amounts (two each) are
        shared, by descriptions whose gates exclude each other
        (test_every_model_gets_at_most_one_fan_sensor,
        test_compressor_speed_gates_are_exclusive,
        test_pump_sensors_follow_the_board,
        test_one_sensor_per_unit_from_the_filled_register,
        TestHeatAmountOnSeries1)."""
        keys = [s.key for s in SENSORS]
        counts = {key: keys.count(key) for key in keys if keys.count(key) > 1}
        assert counts == {
            SensorKey.FAN_SPEED: 3,
            SensorKey.COMPRESSOR_SPEED: 2,
            SensorKey.PUMP_PWM: 3,
            SensorKey.CIRCULATION_PUMP_PWM: 2,
            SensorKey.HEAT_AMOUNT_FLOW_RATE: 2,
            SensorKey.HEAT_AMOUNT_COUNTER: 2,
            SensorKey.HEAT_AMOUNT_HEATING: 2,
            SensorKey.DHW_HEAT_AMOUNT: 2,
        }


class TestNumberPredefined:
    def test_has_entries(self):
        assert len(NUMBER_SENSORS) > 0

    def test_all_have_key(self):
        for n in NUMBER_SENSORS:
            assert n.key is not None
            assert n.luxtronik_key is not None


class TestDatePredefined:
    def test_has_entries(self):
        assert len(CALENDAR_ENTITIES) > 0

    def test_all_have_key(self):
        for d in CALENDAR_ENTITIES:
            assert d.key is not None
            assert d.luxtronik_key is not None


class TestFirmwareVersionFields:
    """Every firmware gate must hold a Version, on every platform.

    Both firmware fields are compared against a Version with `<` / `>`.
    A bare int or an Enum member raises TypeError at entity setup, because
    Version.__lt__ returns NotImplemented and neither int nor Enum defines
    the reflected operator against it - so the failure surfaces as entities
    silently missing from a user's installation, not as a test failure.

    This walks every description the package defines rather than a
    hand-listed set, so a new platform or a new predefined list is covered
    the moment it exists.
    """

    FIELDS = (
        "min_firmware_version_minor",
        "max_firmware_version_minor",
    )

    def test_all_descriptions_use_version_or_none(self):
        descriptions = list(_all_descriptions())
        # Guard the guard: an import that silently yielded nothing would
        # make every assertion below vacuous.
        assert len(descriptions) > 100

        offenders = [
            (type(descr).__name__, descr.key, name, repr(value))
            for descr in descriptions
            for name in self.FIELDS
            if not isinstance(
                (value := getattr(descr, name, None)), (Version, type(None))
            )
        ]
        assert offenders == []

    def test_at_least_one_gate_is_actually_in_use(self):
        """Otherwise the check above passes trivially forever."""
        assert any(
            getattr(descr, name, None) is not None
            for descr in _all_descriptions()
            for name in self.FIELDS
        )


class TestVisibilityGates:
    """Every gate must survive the value its register actually reports."""

    def test_nothing_decides_on_a_visibility_register(self):
        """ID_Visi_* flags read 0 with the hardware present and 1 without it
        (corpus, 2026-12); no gate or presence requirement may name one, and
        descriptions no longer carry a visibility flag at all."""
        descriptions = list(_all_descriptions())
        offenders = [
            (type(descr).__name__, descr.key, key)
            for descr in descriptions
            for key in [k for k, _f in descr.exists_when]
            + [k for r in (descr.required_registers or ()) for k in r.keys]
            if str(key).startswith("visibilities.")
        ]
        assert offenders == []
        assert not any(hasattr(descr, "visibility") for descr in descriptions)

    def test_no_solar_description_declares_a_gate(self):
        """The solar device's gate (the solar detection) decides these. The
        setup cleanup reads declared conditions (a failing model condition
        removes the registry entry, #880), so a solar description with one
        could be created on a solar unit and have its entry deleted at setup.
        """
        offenders = [
            (type(descr).__name__, descr.key)
            for descr in _all_descriptions()
            if descr.device_key is DeviceKey.solar and descr.exists_when
        ]
        assert offenders == []

    def test_no_declared_gate_breaks_on_a_decoded_value(self):
        """A gate register may decode to a name.

        `lux_overrides` gives selection datatypes to parameters as their codes
        become known, and such a register then reads "plus_minus" rather than
        1. A gate that raised on that would abort `async_setup_entry` for the
        whole platform: that is how #773 lost every number entity, not just
        the three gated ones.
        """
        gated = [descr for descr in _all_descriptions() if descr.exists_when]
        # Guard the guard: nothing gated means nothing was checked.
        assert gated

        coord = make_coordinator()
        with (
            patch.object(LuxtronikCoordinator, "get_value", return_value="plus_minus"),
            patch.object(gating, "firmware_incompatible", return_value=False),
            patch.object(gating, "device_key_active", return_value=True),
        ):
            for descr in gated:
                assert isinstance(coord.entity_active(descr), bool), descr.key

    def test_every_entity_active_condition_is_a_register_and_a_formula(self):
        """Each condition is a (register, formula) pair. A bare pair written
        without its enclosing tuple - `exists_when=(LP.X, "!= 0")` - would
        be read as two broken conditions instead of one (#815).
        """
        offenders = [
            (type(descr).__name__, descr.key, condition)
            for descr in _all_descriptions()
            for condition in descr.exists_when
            if not (
                isinstance(condition, tuple)
                and len(condition) == 2
                and isinstance(condition[0], LuxParameter | LuxCalculation)
                and condition[0] != LuxParameter.UNSET
                and isinstance(condition[1], str)
            )
        ]
        assert offenders == []

    def test_every_entity_active_formula_parses(self):
        """A formula that does not parse logs a warning and then falls
        through to True - the entity is created on every install. An empty
        list item (`in 3,,4`, a trailing comma) is the easy way to get there.
        """
        offenders = []
        for descr in _all_descriptions():
            for _register, formula in descr.exists_when:
                if formula.strip() == "exists":
                    continue
                parts = formula.split(maxsplit=1)
                if (
                    len(parts) != 2
                    or parts[0]
                    not in {"==", "!=", "<", "<=", ">", ">=", "in", "not_in"}
                    or (
                        parts[0] in {"in", "not_in"}
                        and "" in [item.strip() for item in parts[1].split(",")]
                    )
                ):
                    offenders.append((type(descr).__name__, descr.key, formula))
        assert offenders == []

    def test_numeric_gates_read_numeric_registers(self):
        """A numeric threshold on a register that decodes to a name fails
        open: `"none" != 0` compares as strings and is True, so the entity
        comes back on every install with nothing in the log (#773, #777).
        P0033 is the likely next one - `LuxRoomThermostatType` already
        exists. If a register here gains a selection datatype, rewrite its
        gate as an `in` list of codes and names, as the MK gates do. Own-register
        numeric gates (P1059, P1119, P0867, ...) are checked too.
        """
        lux_overrides.update_Luxtronik_Parameters()
        parameters = Parameters()
        checked: set[LuxParameter] = set()
        for descr in _all_descriptions():
            for key, formula in descr.exists_when:
                if not isinstance(key, LuxParameter) or formula.strip() == "exists":
                    continue
                threshold = formula.split()[1]
                try:
                    float(threshold)
                except ValueError:
                    continue
                datatype = parameters.get(key.rsplit(".", 1)[1])
                decoded = datatype.from_heatpump(0)
                assert not isinstance(decoded, str), (descr.key, key, decoded)
                checked.add(key)
        # Guard the guard: the P0033 and P1010 gates must be among them.
        assert {
            LuxParameter.P0033_ROOM_THERMOSTAT_TYPE,
            LuxParameter.P1010_IS_TWIN,
        } <= checked


def _descr(key: SensorKey) -> LuxtronikEntityDescription:
    """The one description with this key (modules re-export lists, so dedupe)."""
    found = {id(d): d for d in _all_descriptions() if d.key == key}
    assert len(found) == 1, (key, len(found))
    return next(iter(found.values()))


_LIN_KEYS = {
    SensorKey.HIGH_PRESSURE,
    SensorKey.LOW_PRESSURE,
    SensorKey.SUCTION_COMPRESSOR_TEMPERATURE,
    SensorKey.SUCTION_EVAPORATOR_TEMPERATURE,
    SensorKey.COMPRESSOR_HEATING_TEMPERATURE,
    SensorKey.OVERHEATING_TEMPERATURE,
    SensorKey.OVERHEATING_TARGET_TEMPERATURE,
    SensorKey.COMPRESSOR_HEATER,
}


class TestVisibilityReplacementGates:
    """Where a visibility flag stood in for "is it fitted", a register decides
    existence now (corpus, 2026-12)."""

    def test_compressor2_counters_need_a_counting_compressor_2(self):
        """Not P1010: the L2A407 (V1.90.0, disc. #802) has two compressors in
        one unit, reads P1010 = 0 and counts on both (#957). Every
        single-compressor unit in the corpus reads 0 on both counters."""
        for key, register in (
            (
                SensorKey.COMPRESSOR2_OPERATION_HOURS,
                LuxCalculation.C0058_COMPRESSOR2_OPERATION_HOURS,
            ),
            (SensorKey.COMPRESSOR2_IMPULSES, LuxCalculation.C0059_COMPRESSOR2_IMPULSES),
            (SensorKey.COMPRESSOR2, LuxCalculation.C0058_COMPRESSOR2_OPERATION_HOURS),
        ):
            gate = _descr(key).exists_when
            assert (register, "!= 0") in gate, key
            assert all(k != LuxParameter.P1010_IS_TWIN for k, _ in gate), key

    def test_charging_pump_needs_p0085_charging(self):
        assert (LuxParameter.P0085_DHW_CHARGING_PUMP, "== 1") in _descr(
            SensorKey.DHW_CHARGING_PUMP
        ).exists_when

    def test_external_return_needs_a_connected_sensor(self):
        """An unconnected sensor reads exactly 5.0 on 26 of 43 corpus units,
        the same ones whose controller hides it (V0024 = 0)."""
        descr = _descr(SensorKey.FLOW_OUT_TEMPERATURE_EXTERNAL)
        for reading, active in ((5.0, False), (20.6, True), (36.5, True)):
            coord = make_coordinator(
                calculations={"ID_WEB_Temperatur_TRL_ext": reading}
            )
            assert gating.entity_active(coord, descr) is active, reading

    def test_lin_group_needs_a_high_pressure_reading(self):
        for key in _LIN_KEYS:
            assert (LuxCalculation.C0180_HIGH_PRESSURE, "!= 0.0") in _descr(
                key
            ).exists_when, key

    def test_compressor_heater_needs_its_temperature_sensor(self):
        """The MSW 10-30 and the LW SEC 2 have no such sensor and read 0.0."""
        for key in (
            SensorKey.COMPRESSOR_HEATING_TEMPERATURE,
            SensorKey.COMPRESSOR_HEATER,
        ):
            assert (
                LuxCalculation.C0177_COMPRESSOR_HEATING_TEMPERATURE,
                "!= 0.0",
            ) in _descr(key).exists_when, key

    def test_heat_source_input_needs_a_wired_sensor(self):
        assert (
            LuxCalculation.C0019_HEAT_SOURCE_INPUT_TEMPERATURE,
            "!= -50.0",
        ) in _descr(SensorKey.HEAT_SOURCE_INPUT_TEMPERATURE).exists_when

    def test_external_energy_source_needs_a_connected_sensor(self):
        """Every corpus unit reads 0.0 or 5.0 with nothing connected (#977).
        75.0, the placeholder on other channels, is a real temperature for a
        stove-fed buffer tank, so it must not hide the sensor."""
        descr = _descr(SensorKey.EXTERNAL_ENERGY_SOURCE_TEMPERATURE)
        for reading, active in (
            (0.0, False),
            (5.0, False),
            (28.1, True),
            (75.0, True),
        ):
            coord = make_coordinator(calculations={"ID_WEB_Temperatur_TEE": reading})
            assert gating.entity_active(coord, descr) is active, reading

    def test_sought_entities_start_enabled(self):
        """Users went looking for these (#76, #504, #528, #895)."""
        for key in (
            SensorKey.HEAT_SOURCE_INPUT_TEMPERATURE,
            SensorKey.HEAT_SOURCE_OUTPUT_TEMPERATURE,
            SensorKey.CURRENT_POWER_CONSUMPTION,
            SensorKey.CURRENT_HEAT_OUTPUT,
        ):
            assert _descr(key).entity_registry_enabled_default is not False, key


class TestShortBlockGates:
    """Registers that a short block (V1.73: 1021 parameters, 183 calculations)
    does not return sit below UPSTREAM_MAX_DEFINED_INDEX, where `key_exists`
    deliberately says yes (#765). Their entities declare a gate - `exists` on
    their own register when nothing else applies - because any gate turns on
    the own-register check, or they are created and stay on unknown.
    """

    # First index past the shortest block in the diagnostics corpus (V1.73).
    SHORTEST_BLOCK = {LuxParameter: 1021, LuxCalculation: 183}

    def test_every_own_register_in_the_blind_range_is_gated(self):
        upstream_max = {
            LuxParameter: UPSTREAM_MAX_DEFINED_INDEX[CONF_PARAMETERS],
            LuxCalculation: UPSTREAM_MAX_DEFINED_INDEX[CONF_CALCULATIONS],
        }
        # Sets: `_all_descriptions` yields a list once per module importing it.
        in_range: set[object] = set()
        offenders: set[object] = set()
        for descr in _all_descriptions():
            key = descr.luxtronik_key
            group = type(key)
            if group not in upstream_max:
                continue
            match = re.match(r"[PC](\d{4})", key.name)
            if match is None:
                continue
            index = int(match[1])
            if not self.SHORTEST_BLOCK[group] <= index <= upstream_max[group]:
                continue
            in_range.add(descr.key)
            if not descr.exists_when:
                offenders.add((type(descr).__name__, descr.key, key.name))
        assert offenders == set()
        # Guard the guard: the range is not empty, and it holds a parameter
        # and a calculation that rely on `exists` alone.
        assert {SensorKey.SMART_GRID_MODE, SensorKey.PUMP_PWM} <= in_range


class TestSilentMode:
    """The inverter silent mode (#882): switch P1087, program select P1092
    and the "week" schedule over 1093-1113.

    Every unit with a long enough parameter block returns these registers,
    brine and fixed-speed units included (they read off/week), so all three
    are gated on the models whose compressor control applies silent mode
    rather than on register presence.
    """

    _GATE = ((LuxCalculation.C0078_MODEL_CODE, f"in {SILENT_MODE_MODELS}"),)

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            # Air inverters (#882), by name and by raw code.
            ("LP8V", True),
            (88, True),
            ("LD9V", True),
            # Firmware V3.92.3 applies it in the second inverter generation's
            # air and brine control too: the LW V4 and the SP...V.
            ("LW V4", True),
            (84, True),
            ("SP12V", True),
            # The MSW brine inverter control never reads it.
            ("MSW4-16", False),
            # Fixed speed.
            ("LD5", False),
            # An unknown model code rules nothing out (#983).
            (None, True),
        ],
    )
    def test_models(self, model, expected):
        coord = make_coordinator(
            calculations={"ID_WEB_Code_WP_akt": model},
            parameters={"SILENT_MODE": "off"},
        )
        switch = next(d for d in SWITCHES if d.key == SensorKey.SILENT_MODE)
        assert gating.entity_active(coord, switch) is expected

    def test_switch(self):
        switch = next(d for d in SWITCHES if d.key == SensorKey.SILENT_MODE)
        assert switch.luxtronik_key == LuxParameter.P1087_SILENT_MODE
        assert (switch.on_state, switch.off_state) == ("on", "off")
        assert switch.exists_when == self._GATE

    def test_program_select(self):
        from custom_components.luxtronik2.select_entities_predefined import (
            SELECT_ENTITIES,
            TIMER_PROGRAM_RAW_OPTIONS,
        )

        select = next(
            d for d in SELECT_ENTITIES if d.key == SensorKey.TIMER_SILENT_MODE_PROGRAM
        )
        assert select.luxtronik_key == LuxParameter.P1092_TIMER_PROGRAM_SILENT_MODE
        assert select.device_key is DeviceKey.heatpump
        assert select.raw_option_map == TIMER_PROGRAM_RAW_OPTIONS
        assert select.exists_when == self._GATE

    def test_schedules(self):
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        schedules = [
            d
            for d in TIMER_SCHEDULE_ENTITIES
            if d.mode_selector_name == "ID_Einst_SuSilence"
        ]
        # week, weekdays, weekend and seven days
        assert len(schedules) == 10
        for schedule in schedules:
            assert str(schedule.key).startswith("timer_silent_mode_schedule_")
            assert schedule.device_key is DeviceKey.heatpump
            # The selector stands in as the entity's own register (#738).
            assert (
                schedule.luxtronik_key == LuxParameter.P1092_TIMER_PROGRAM_SILENT_MODE
            )
            assert schedule.exists_when == self._GATE


class TestEnergyManagementDevice:
    """Smart Grid, utility lock and power limitation share one device (#880)."""

    @staticmethod
    def _keys_on(device_key: DeviceKey) -> set[str]:
        descriptions = [*_all_descriptions(), EVU2_MANUAL_SWITCH]
        return {str(d.key) for d in descriptions if d.device_key == device_key}

    def test_exactly_these_descriptions_sit_on_the_energy_management_device(self):
        assert self._keys_on(DeviceKey.energy_management) == {
            "smart_grid_mode",
            "smart_grid_status",
            "evu_unlocked",
            "evu2",
            "evu2_manual",
            "electrical_power_limitation_switch",
            "electrical_power_limitation_value",
            "thermal_power_limitation_switch",
            "thermal_power_limitation_heating",
            "thermal_power_limitation_water",
            "thermal_power_limitation_cooling",
            "smart_grid_heating_reduction",
            "smart_grid_heating_increase",
            "smart_grid_dhw_increase",
        }

    def test_dhw_offset_still_needs_hot_water(self):
        """It lost the hot water device's gate when it moved (#880)."""
        gated = {
            str(d.key): d.device_gate
            for d in [*_all_descriptions(), EVU2_MANUAL_SWITCH]
            if d.device_gate is not None
        }
        assert gated.pop("smart_grid_dhw_increase") is DeviceKey.domestic_water
        # The cooling targets are the only other gated descriptions.
        assert set(gated) == {f"cooling_target_temperature_mk{n}" for n in (1, 2, 3)}

    def test_pv_mode_selector_stays_on_the_heatpump(self):
        """P0119 is the pool/PV register; pool and PV can't be told apart (#571)."""
        assert "pv_mode_selector" in self._keys_on(DeviceKey.heatpump)


class TestPumpNames:
    """Each pump is named after the HMD2 manual's outputs list (83055600d, p16).

    "Circulation" is the tap-water circulation pump (ZIP) alone. The other
    pumps (HUP, ZUP, BUP and the heat source pump VBO) are circulating pumps
    (Umwälzpumpe), and each carries the output abbreviation the controller
    shows, so the names can't be mistaken for each other.
    """

    _TRANSLATIONS = Path(luxtronik2.__file__).parent / "translations"
    _ABBREVIATIONS = {
        ("binary_sensor", "pump_flow"): "VBO",
        ("binary_sensor", "circulation_pump_heating"): "HUP",
        ("binary_sensor", "additional_circulation_pump"): "ZUP",
        ("binary_sensor", "dhw_recirculation_pump"): "BUP",
        ("binary_sensor", "dhw_charging_pump"): "BLP",
        ("sensor", "pump_pwm"): "VBO",
        ("sensor", "pump_flow_delta"): "VBO",
        ("sensor", "pump_flow_delta_target"): "VBO",
        ("sensor", "circulation_pump_pwm"): "HUP",
        ("sensor", "circulation_pump_delta"): "HUP",
        ("sensor", "circulation_pump_delta_target"): "HUP",
    }
    # The tap-water circulation pump's word, per language.
    _ZIP_WORDS = {
        "en": "circulation",
        "de": "zirkulation",
        "nl": "circulatie",
        "cs": "cirkulac",
        "pl": "cyrkulac",
    }

    def _names(self, language: str) -> dict[str, dict[str, Any]]:
        return json.loads(
            (self._TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8")
        )["entity"]

    def test_bup_follows_the_manual(self):
        expected = {
            "en": "Hot water circulating pump (BUP)",
            "de": "Trinkwarmwasserumwälzpumpe (BUP)",
            "nl": "Warmwateromlooppomp (BUP)",
            "cs": "Oběhové čerpadlo TUV (BUP)",
            "pl": "Pompa obiegowa podgrzewu c.w.u. (BUP)",
        }
        for language, name in expected.items():
            entities = self._names(language)["binary_sensor"]
            assert entities["dhw_recirculation_pump"]["name"] == name, language

    def test_every_pump_carries_its_output_abbreviation(self):
        for language in self._ZIP_WORDS:
            entities = self._names(language)
            for (platform, key), abbreviation in self._ABBREVIATIONS.items():
                name = entities[platform][key]["name"]
                assert f"({abbreviation})" in name, (language, key, name)

    def test_only_the_circulation_pump_is_called_circulation(self):
        for language, word in self._ZIP_WORDS.items():
            entities = self._names(language)
            for platform, key in [
                *self._ABBREVIATIONS,
                ("number", "heating_maximum_circulation_pump_speed"),
                ("sensor", "heating_pump_pwm"),
            ]:
                name = entities[platform][key]["name"].lower()
                assert word not in name, (language, key, name)

    def test_no_two_pump_outputs_share_a_name(self):
        outputs = [
            "pump_flow",
            "circulation_pump_heating",
            "additional_circulation_pump",
            "dhw_recirculation_pump",
            "dhw_charging_pump",
            "dhw_circulation_pump",
        ]
        for language in self._ZIP_WORDS:
            entities = self._names(language)["binary_sensor"]
            names = [entities[key]["name"] for key in outputs]
            assert len(set(names)) == len(names), (language, names)


class TestCirculationAndSolarDevices:
    """Circulation pump and Solar entities sit on their own devices (#880)."""

    _TRANSLATIONS = Path(luxtronik2.__file__).parent / "translations"
    _CIRCULATION_KEYS = {
        "circulation_on_time",
        "circulation_off_time",
        "timer_circulation_program",
        "dhw_circulation_pump",
        *(
            f"timer_circulation_schedule_{day}"
            for day in (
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
        ),
    }
    _SOLAR_KEYS = {
        "solar_pump",
        "solar_collector_temperature",
        "solar_buffer_temperature",
        "operation_hours_solar",
        "solar_pump_on_difference_temperature",
        "solar_pump_off_difference_temperature",
        "solar_pump_off_max_difference_temperature_boiler",
        "solar_pump_max_temperature_collector",
    }
    # The device name carries these words, so the entity names must not.
    _DEVICE_WORDS = {
        "en": ("circulation", "solar"),
        "de": ("zirkulation", "solar"),
        "nl": ("circulatie", "zonne"),
        "cs": ("cirkulac", "solár"),
        "pl": ("cyrkulac", "solar", "obieg"),
    }

    @staticmethod
    def _keys_on(device_key: DeviceKey) -> set[str]:
        return {str(d.key) for d in _all_descriptions() if d.device_key == device_key}

    def test_exactly_these_descriptions_sit_on_the_circulation_device(self):
        assert self._keys_on(DeviceKey.circulation_pump) == self._CIRCULATION_KEYS

    def test_exactly_these_descriptions_sit_on_the_solar_device(self):
        assert self._keys_on(DeviceKey.solar) == self._SOLAR_KEYS

    def test_dhw_circulation_pump_carries_the_p0085_gate(self):
        """It duplicated dhw_charging_pump on charging-pump units."""
        # Modules that import the list yield it again: check every copy.
        gates = {
            d.exists_when
            for d in _all_descriptions()
            if str(d.key) == "dhw_circulation_pump"
        }
        assert gates == {((LuxParameter.P0085_DHW_CHARGING_PUMP, "!= 1"),)}

    def test_circulation_and_solar_names_drop_the_device_word(self):
        for language, words in self._DEVICE_WORDS.items():
            entities = json.loads(
                (self._TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8")
            )["entity"]
            for key in self._CIRCULATION_KEYS | self._SOLAR_KEYS:
                domain = next(d for d, v in entities.items() if key in v)
                name = entities[domain][key]["name"].lower()
                assert not any(w in name for w in words), (language, key, name)


class TestMixingCircuitDevices:
    """Each mixing circuit's entities sit on that circuit's own device (#880)."""

    _TRANSLATIONS = Path(luxtronik2.__file__).parent / "translations"
    _LANGUAGES = ("en", "de", "nl", "cs", "pl")

    @staticmethod
    def _circuit_keys(n: int) -> set[str]:
        return {
            f"heating_curve_circuit{n}_end_temperature",
            f"heating_curve_circuit{n}_parallel_shift_temperature",
            f"heating_curve_circuit{n}_night_temperature",
            f"heating_mode_mk{n}",
            f"flow_in_circuit{n}_temperature",
            f"flow_in_circuit{n}_target_temperature",
            f"cooling_target_temperature_mk{n}",
        }

    @staticmethod
    def _keys_on(device_key: DeviceKey) -> set[str]:
        return {str(d.key) for d in _all_descriptions() if d.device_key == device_key}

    def test_exactly_these_descriptions_sit_on_each_circuit_device(self):
        for n in (1, 2, 3):
            assert self._keys_on(DeviceKey[f"mixing_circuit_{n}"]) == (
                self._circuit_keys(n)
            )

    def test_cooling_targets_keep_the_cooling_gate(self):
        by_key = {str(d.key): d for d in _all_descriptions()}
        for n, type_register in (
            (1, LuxParameter.P0042_MIXING_CIRCUIT1_TYPE),
            (2, LuxParameter.P0130_MIXING_CIRCUIT2_TYPE),
            (3, LuxParameter.P0780_MIXING_CIRCUIT3_TYPE),
        ):
            description = by_key[f"cooling_target_temperature_mk{n}"]
            assert description.device_gate is DeviceKey.cooling
            assert description.exists_when == (
                (type_register, "in 3,4,cooling,heating_cooling"),
            )

    def test_circuit_names_carry_no_circuit_number(self):
        """The device name carries the number, so the entity name must not."""
        for language in self._LANGUAGES:
            entities = json.loads(
                (self._TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8")
            )["entity"]
            for n in (1, 2, 3):
                for key in self._circuit_keys(n):
                    domain = next(d for d, v in entities.items() if key in v)
                    name = entities[domain][key]["name"]
                    assert not any(c in name for c in "123"), (language, key, name)


class TestEntityGroups:
    """The options dialog hides timer schedules and away dates per group (#880).

    The groups are declared on the descriptions; these pin which entity
    belongs to which group, and that every group has a home in the dialog.
    """

    def test_schedule_groups_follow_their_circuit(self):
        from custom_components.luxtronik2.const import EntityGroup
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        by_device = {
            DeviceKey.domestic_water: EntityGroup.SCHEDULES_DHW,
            DeviceKey.heating: EntityGroup.SCHEDULES_HEATING,
            DeviceKey.circulation_pump: EntityGroup.SCHEDULES_CIRCULATION,
            DeviceKey.ventilation: EntityGroup.SCHEDULES_VENTILATION,
            DeviceKey.heatpump: EntityGroup.SCHEDULES_SILENT_MODE,
        }
        for description in TIMER_SCHEDULE_ENTITIES:
            assert description.entity_group is by_device[description.device_key], (
                description.key
            )

    def test_away_date_groups(self):
        from custom_components.luxtronik2.const import EntityGroup

        assert {d.key: d.entity_group for d in CALENDAR_ENTITIES} == {
            SensorKey.AWAY_DHW_STARTDATE: EntityGroup.AWAY_DHW,
            SensorKey.AWAY_DHW_ENDDATE: EntityGroup.AWAY_DHW,
            SensorKey.AWAY_HEATING_STARTDATE: EntityGroup.AWAY_HEATING,
            SensorKey.AWAY_HEATING_ENDDATE: EntityGroup.AWAY_HEATING,
        }

    def test_only_grouped_platforms_carry_a_group(self):
        """The setup remover only walks `GROUPED_ENTITIES`: a group declared
        anywhere else would hide an entity but never remove its entry."""
        from custom_components.luxtronik2.entity_groups import GROUPED_ENTITIES

        grouped = {id(d) for _, descriptions in GROUPED_ENTITIES for d in descriptions}
        stray = [
            d.key
            for d in _all_descriptions()
            if id(d) not in grouped and d.entity_group is not None
        ]
        assert not stray

    def test_every_group_has_a_section_and_entities(self):
        from custom_components.luxtronik2.const import (
            ENTITY_GROUP_SECTIONS,
            EntityGroup,
        )
        from custom_components.luxtronik2.entity_groups import GROUPED_ENTITIES

        in_sections = [g for groups in ENTITY_GROUP_SECTIONS.values() for g in groups]
        assert sorted(in_sections) == sorted(EntityGroup)
        used = {
            d.entity_group for _, descriptions in GROUPED_ENTITIES for d in descriptions
        }
        assert used == set(EntityGroup)

    def test_disabled_entity_groups_ignores_unknown_values(self):
        """A stored group a later release dropped, or a hand-edited entry,
        must not break setup."""
        from custom_components.luxtronik2.const import (
            CONF_DISABLED_ENTITY_GROUPS,
            EntityGroup,
        )
        from custom_components.luxtronik2.entity_groups import (
            disabled_entity_groups,
        )

        assert disabled_entity_groups(
            {CONF_DISABLED_ENTITY_GROUPS: ["schedules_dhw", "gone"]}
        ) == frozenset({EntityGroup.SCHEDULES_DHW})
        assert disabled_entity_groups({}) == frozenset()
        assert (
            disabled_entity_groups({CONF_DISABLED_ENTITY_GROUPS: None}) == frozenset()
        )


def test_smart_grid_status_requires_its_inputs_returned():
    """It has no register of its own and reads all three inputs; `key_exists`
    would say yes for P1030 and C0185 on a short block ending before them
    (#765), so each must have been returned.
    """
    sg = next(d for d in SENSORS_STATUS if d.key == SensorKey.SMART_GRID_STATUS)
    assert presence_requirements(sg) == (
        PresenceRequirement(
            (
                LuxParameter.P1030_SMART_GRID_SWITCH,
                LuxCalculation.C0031_EVU_UNLOCKED,
                LuxCalculation.C0185_EVU2,
            ),
            RegisterPresence.RETURNED,
        ),
    )


def test_every_cop_requires_both_sides_of_its_ratio():
    """DEFINED, as before: a COP was created when `key_exists` held for both."""
    for descr in SENSORS_COP:
        assert presence_requirements(descr) == (
            PresenceRequirement((descr.numerator_key, descr.denominator_key)),
        ), descr.key


def test_every_sum_requires_any_summand_returned():
    """One returned summand is enough; RETURNED because P1059 lies where
    `key_exists` says yes on a short block that ends before it (#765).
    """
    for descr in SENSORS_SUM:
        assert presence_requirements(descr) == (
            PresenceRequirement(
                descr.summand_keys, RegisterPresence.RETURNED, any_of=True
            ),
        ), descr.key


def test_every_derived_description_declares_what_it_reads():
    """Successor of the "gated description has a register of its own" guard.

    A description without a register of its own (UNSET) may carry a gate,
    but `presence_requirements` then keeps the unmeetable `(UNSET,)` default
    unless `required_registers` names what it reads - the entity would be
    silently never created. Timer schedule blocks (`text.py` does not use
    `active_descriptions`) and the EVU2 manual switch (a code rule) are the
    two by-design exceptions. No requirement may name UNSET either: a
    RETURNED one would log an error reading it.
    """
    exempt_types = {"LuxtronikTimerScheduleTextDescription"}
    undeclared = [
        (type(descr).__name__, descr.key)
        for descr in _all_descriptions()
        if descr.luxtronik_key == LuxParameter.UNSET
        and descr.required_registers is None
        and type(descr).__name__ not in exempt_types
        and descr != EVU2_MANUAL_SWITCH
    ]
    naming_unset = [
        (type(descr).__name__, descr.key)
        for descr in _all_descriptions()
        for requirement in descr.required_registers or ()
        if LuxParameter.UNSET in requirement.keys
    ]
    assert undeclared == []
    assert naming_unset == []
