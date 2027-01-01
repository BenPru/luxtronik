"""Tests for custom_components.luxtronik2.lux_overrides."""

from __future__ import annotations

from luxtronik.calculations import Calculations
from luxtronik.datatypes import (
    BivalenceLevel,
    Celsius,
    HeatpumpCode,
    Kelvin,
    MainMenuStatusLine1,
    MainMenuStatusLine2,
    MainMenuStatusLine3,
    Percent2,
    SwitchoffFile,
    Unknown,
)
from luxtronik.parameters import Parameters
from luxtronik.visibilities import Visibilities
import pytest

from custom_components.luxtronik2 import lux_overrides
from custom_components.luxtronik2.common import key_exists
from custom_components.luxtronik2.const import (
    CONF_CALCULATIONS,
    CONF_PARAMETERS,
    CONF_VISIBILITIES,
    PARSED_COUNT_ATTR,
    WRITABLE_PARAMETER_PREFIXES,
    LuxCalculation as LC,
    LuxStatus1Option,
    LuxStatus3Option,
    LuxSwitchoffReason,
)
from custom_components.luxtronik2.model import LuxtronikCoordinatorData


class TestUpdateLuxtronikStatusLineCodes:
    """The main-menu status lines as the controller firmware itself names them.

    Read from MainDisplay::writeFirstMainScreenLine / writeSecondMainScreenLine
    / writeStatusLine in firmware V3.89.3 (unstripped). The library's line 1
    table is shifted by one from code 3 on, and all three lack the fault codes.
    """

    def test_line_1_follows_the_firmware(self):
        lux_overrides.update_Luxtronik_StatusLineCodes()
        assert MainMenuStatusLine1.codes == {
            0: "heatpump running",
            1: "heatpump idle",
            2: "heatpump coming",
            3: "heatpump shutdown",
            4: "errorcode slot 0",
            5: "defrost",
            6: "waiting on LIN connection",
            7: "compressor heating up",
            8: "heatpump shutdown",
        }

    def test_line_2_adds_the_fault_code(self):
        lux_overrides.update_Luxtronik_StatusLineCodes()
        assert MainMenuStatusLine2.codes == {0: "since", 1: "in", 2: "fault"}

    def test_line_3_adds_codes_the_library_lacks(self):
        lux_overrides.update_Luxtronik_StatusLineCodes()
        codes = MainMenuStatusLine3.codes
        assert codes[0] == "heating"
        # The library misspells "energy" here, which matched no option.
        assert codes[13] == "heating external energy source"
        assert codes[17] == "second heat generator 1 active"
        assert {k: codes[k] for k in (15, 18, 19, 20)} == {
            15: "fault",
            18: "compressor heater",
            19: "domestic water post heating",
            20: "pressure compensation",
        }
        assert 11 not in codes

    @pytest.mark.parametrize(
        ("datatype", "key", "options"),
        [
            (MainMenuStatusLine1, "status_line_1", {e.value for e in LuxStatus1Option}),
            (MainMenuStatusLine2, "status_line_2", None),
            (MainMenuStatusLine3, "status_line_3", {e.value for e in LuxStatus3Option}),
        ],
    )
    def test_every_name_is_an_option_and_translated(self, datatype, key, options):
        """A decoded name the sensor cannot show is an invalid ENUM state."""
        import json
        from pathlib import Path

        from custom_components.luxtronik2.sensor_entities_predefined import SENSORS

        lux_overrides.update_Luxtronik_StatusLineCodes()
        folder = (
            Path(__file__).resolve().parent.parent
            / "custom_components"
            / "luxtronik2"
            / "translations"
        )
        if options is None:
            options = set(next(d for d in SENSORS if d.key == key).options or ())
        for lang in ("en", "de", "nl", "cs", "pl"):
            translations = json.loads((folder / f"{lang}.json").read_text("utf-8"))
            states = translations["entity"]["sensor"][key]["state"]
            for name in datatype.codes.values():
                value = name.replace(" ", "_").replace("/", "_").lower()
                assert value in options, value
                assert value in states, (lang, value)


class TestUpdateLuxtronikHeatpumpCodes:
    def test_codes_updated(self):
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_HeatpumpCodes,
        )

        update_Luxtronik_HeatpumpCodes()
        assert 0 in HeatpumpCode.codes
        assert HeatpumpCode.codes[0] == "ERC"
        assert HeatpumpCode.codes[27] == "L1S"
        assert HeatpumpCode.codes[88] == "LP8V"
        assert HeatpumpCode.codes[89] == "LP11V"
        # alpha innotec Hybrox 16, read off the controller display (#819)
        assert HeatpumpCode.codes[90] == "LP16V"
        assert len(HeatpumpCode.codes) == 106

    def test_codes_from_the_firmware_type_table(self):
        """Codes 91-102 as the V3.92.3 firmware's heat pump type table names
        them (#881). That table also holds every code confirmed on a real
        unit (77 LD9V, 85 LW SEC 2, 87-90 LP5V-LP16V) at the same position."""
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_HeatpumpCodes,
        )

        update_Luxtronik_HeatpumpCodes()
        assert {code: HeatpumpCode.codes[code] for code in range(91, 103)} == {
            91: "LP21V",
            92: "LP24V",
            93: "LP31V",
            94: "LPI4V",
            95: "LPI7V",
            96: "LPI10V",
            97: "SP4V",
            98: "SP6V",
            99: "SP12V",
            100: "SP16V",
            101: "LP5V_SE",
            102: "LP8V_SE",
        }

    def test_codes_only_series_1_and_2_firmware_knows(self):
        """Codes 103-105 follow LP8V_SE in V1.90.1 and V2.90.1; a Novelan
        LAD 9 on V2.89.0 reports 105 (#983)."""
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_HeatpumpCodes,
        )

        update_Luxtronik_HeatpumpCodes()
        assert {code: HeatpumpCode.codes[code] for code in range(103, 106)} == {
            103: "E-LD5",
            104: "E-LD7",
            105: "E-LD9",
        }


class TestUpdateLuxtronikParameters:
    def test_parameters_updated(self):
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        # Check that custom parameters are now in the class-level dict
        assert 1148 in Parameters.parameters
        assert Parameters.parameters[1148].name == "HEATING_TARGET_TEMP_ROOM_THERMOSTAT"

        assert 258 in Calculations.calculations
        assert Calculations.calculations[258].name == "RBE_Version"
        assert Calculations.calculations[258].from_heatpump(205) == "2.05"

    def test_parameters_to_add_update_keeps_explicit_names(self):
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        Parameters.parameters[973] = Unknown("Existing_Name", True)

        update_Luxtronik_Parameters()

        updated = Parameters.parameters[973]
        assert isinstance(updated, Celsius)
        assert updated.name == "ID_Einst_BW_max"

    def test_bulk_class_updates_can_target_numeric_ranges(self):
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameter_Classes,
        )

        Parameters.parameters[973] = Unknown("ID_Einst_BW_max", True)
        Parameters.parameters[980] = Unknown("ID_RBE_Einflussfaktor_RT_akt", True)

        update_Luxtronik_Parameter_Classes(range(973, 981), Celsius)

        assert isinstance(Parameters.parameters[973], Celsius)
        assert Parameters.parameters[973].name == "ID_Einst_BW_max"
        assert isinstance(Parameters.parameters[980], Celsius)
        assert Parameters.parameters[980].name == "ID_RBE_Einflussfaktor_RT_akt"

    def test_bulk_class_updates_skip_unknown_numbers(self):
        """A number with no existing upstream entry is silently skipped, not created."""
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameter_Classes,
        )

        Parameters.parameters.pop(999999, None)
        Parameters.parameters[973] = Unknown("ID_Einst_BW_max", True)

        update_Luxtronik_Parameter_Classes([999999, 973], Celsius)

        assert 999999 not in Parameters.parameters
        assert isinstance(Parameters.parameters[973], Celsius)

    def test_bulk_class_updates_rejects_non_base_datatype(self):
        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameter_Classes,
        )

        with pytest.raises(TypeError):
            update_Luxtronik_Parameter_Classes([973], str)


@pytest.fixture
def restore_init():
    """The isolation patches `__init__` process-wide behind a module flag, so
    both are put back together, as `restore_parse` does for `parse`."""
    originals = {cls: cls.__init__ for cls in (Parameters, Calculations, Visibilities)}
    flag = lux_overrides._INSTANCE_DATA_ISOLATED
    lux_overrides._INSTANCE_DATA_ISOLATED = False
    yield originals
    for cls, init in originals.items():
        cls.__init__ = init
    lux_overrides._INSTANCE_DATA_ISOLATED = flag


class TestIsolateInstanceData:
    @pytest.mark.parametrize(
        ("cls", "group"),
        [
            (Parameters, "parameters"),
            (Calculations, "calculations"),
            (Visibilities, "visibilities"),
        ],
    )
    def test_instances_keep_their_own_values(self, restore_init, cls, group):
        """Two heat pumps must not overwrite each other's readings (#515).
        Separate dicts are not enough: the entries hold the values, so those
        must be copies too."""
        lux_overrides.isolate_instance_data()
        assert cls.__init__ is not restore_init[cls]

        def values(instance):
            return [entry.value for entry in getattr(instance, group).values()][:20]

        first, second = cls(), cls()
        first.parse([1] * 20)
        before = values(first)
        second.parse([0] * 20)

        assert values(first) == before
        assert values(second) != before

    def test_second_call_does_not_patch_again(self, restore_init):
        lux_overrides.isolate_instance_data()
        installed = {cls: cls.__init__ for cls in restore_init}
        lux_overrides.isolate_instance_data()
        assert {cls: cls.__init__ for cls in restore_init} == installed


class TestSecondsToHours:
    def test_from_heatpump_rounds_to_nearest_half_hour(self):
        from custom_components.luxtronik2.lux_overrides import SecondsToHours

        converter = SecondsToHours("Extra_DHW_duration", True)
        assert converter.from_heatpump(0) == 0.0
        assert converter.from_heatpump(900) == 0.0
        assert converter.from_heatpump(1800) == 0.5
        assert converter.from_heatpump(2700) == 1.0
        assert converter.from_heatpump(3600) == 1.0
        assert converter.from_heatpump(5400) == 1.5

    def test_to_heatpump_preserves_half_hour_steps(self):
        from custom_components.luxtronik2.lux_overrides import SecondsToHours

        converter = SecondsToHours("Extra_DHW_duration", True)
        assert converter.to_heatpump(0.5) == 1800
        assert converter.to_heatpump(1.0) == 3600
        assert converter.to_heatpump(1.5) == 5400


class TestEnergy2:
    """0.01 kWh per count, a hundredth of a kilowatt-hour, against the
    library's own Energy which is a tenth. Which registers belong on which is
    measured, not documented - see TestEnergyInputScaling in test_sensor.py.
    """

    def test_from_heatpump_divides_by_hundred(self):
        from custom_components.luxtronik2.lux_overrides import Energy2

        converter = Energy2("HEAT_ENERGY_INPUT", False)
        assert converter.from_heatpump(0) == 0.0
        assert converter.from_heatpump(269938) == 2699.38

    def test_to_heatpump_round_trips(self):
        from custom_components.luxtronik2.lux_overrides import Energy2

        converter = Energy2("HEAT_ENERGY_INPUT", False)
        assert converter.to_heatpump(2699.38) == 269938
        assert converter.to_heatpump(0.0) == 0

    @pytest.mark.parametrize(
        ("value", "raw"), [(0.29, 29), (0.57, 57), (-81.85, -8185)]
    )
    def test_to_heatpump_rounds_instead_of_truncating(self, value, raw):
        # 0.29 * 100 == 28.999999999999996 in binary floating point, which
        # int() truncated to 28.
        from custom_components.luxtronik2.lux_overrides import Energy2

        converter = Energy2("HEAT_ENERGY_INPUT", False)
        assert converter.to_heatpump(value) == raw


class TestTimeOfDay:
    from custom_components.luxtronik2.lux_overrides import TimeOfDay

    def test_from_heatpump_formats_hours_and_minutes(self):
        assert self.TimeOfDay.from_heatpump(6 * 3600) == "06:00"
        assert self.TimeOfDay.from_heatpump(22 * 3600 + 30 * 60) == "22:30"

    def test_from_heatpump_drops_seconds(self):
        """The controller can only set whole minutes, so seconds are noise.

        Rendering them would also widen the value past what the schedule
        text entities allow: `_attr_native_max` there budgets 11 characters
        per "HH:MM-HH:MM" pair.
        """
        assert self.TimeOfDay.from_heatpump(6 * 3600 + 15) == "06:00"
        assert self.TimeOfDay.from_heatpump(6 * 3600 + 59) == "06:00"
        assert self.TimeOfDay.from_heatpump(59) == "00:00"

    def test_from_heatpump_is_always_five_characters(self):
        """The invariant `_attr_native_max` in text.py is sized against."""
        for raw in range(0, 24 * 3600, 617):
            assert len(self.TimeOfDay.from_heatpump(raw)) == 5

    def test_from_heatpump_non_int_returns_none(self):
        assert self.TimeOfDay.from_heatpump("06:00") is None
        assert self.TimeOfDay.from_heatpump(None) is None

    def test_to_heatpump_parses_hours_and_minutes(self):
        assert self.TimeOfDay.to_heatpump("06:00") == 6 * 3600
        assert self.TimeOfDay.to_heatpump("22:30") == 22 * 3600 + 30 * 60

    def test_to_heatpump_parses_seconds_when_present(self):
        assert self.TimeOfDay.to_heatpump("06:00:15") == 6 * 3600 + 15

    def test_to_heatpump_passes_through_int_for_backward_compatibility(self):
        assert self.TimeOfDay.to_heatpump(21600) == 21600

    def test_to_heatpump_non_str_non_int_returns_none(self):
        assert self.TimeOfDay.to_heatpump(None) is None
        assert self.TimeOfDay.to_heatpump(1.5) is None

    def test_roundtrip(self):
        raw = self.TimeOfDay.to_heatpump("07:30")
        assert self.TimeOfDay.from_heatpump(raw) == "07:30"


class TestTimeOfDay2:
    """Packed start/end window, as upstream `main` types 896-955.

    The six raw values are the ventilation week block of the first unit
    with a live module (#789, diagnostics 210304_08d), reconstructed from
    the dump's `TimeOfDay` rendering: that drops seconds, so the high
    (end) halves are exact while the low (start) halves are assumed to sit
    on the full minute. Low 16 bits = start minute-of-day, high 16 bits =
    end minute-of-day.
    """

    from custom_components.luxtronik2.lux_overrides import TimeOfDay2

    _SAMPLED = (
        (0x01FE012C, "05:00-08:30"),
        (0x02940258, "10:00-11:00"),
        (0x04EC04B0, "20:00-21:00"),
        (0x012C0528, "22:00-05:00"),
        (0x02EE02D0, "12:00-12:30"),
        (0x03DE03C0, "16:00-16:30"),
    )

    def test_from_heatpump_decodes_the_sampled_registers(self):
        for raw, rendered in self._SAMPLED:
            assert self.TimeOfDay2.from_heatpump(raw) == rendered, hex(raw)

    def test_from_heatpump_zero_pads_hours(self):
        """Upstream renders "5:00-8:30"; the text entities budget a fixed
        11-character pair, so hours are padded here."""
        assert self.TimeOfDay2.from_heatpump(0x01FE012C) == "05:00-08:30"
        assert self.TimeOfDay2.from_heatpump(0) == "00:00-00:00"

    def test_from_heatpump_is_eleven_characters_for_any_minute_of_day_pair(self):
        """The invariant the schedule text entities' `native_max` assumes.

        A half outside the day (a garbage register) renders wider; the
        entity guard in `text.py` is what catches that.
        """
        for start in range(0, 24 * 60, 97):
            for end in range(0, 24 * 60, 131):
                raw = (end << 16) | start
                assert len(self.TimeOfDay2.from_heatpump(raw)) == 11, hex(raw)

    def test_from_heatpump_non_int_returns_none(self):
        assert self.TimeOfDay2.from_heatpump("05:00-08:30") is None
        assert self.TimeOfDay2.from_heatpump(None) is None
        assert self.TimeOfDay2.from_heatpump(1.5) is None

    def test_to_heatpump_packs_start_low_and_end_high(self):
        for raw, rendered in self._SAMPLED:
            assert self.TimeOfDay2.to_heatpump(rendered) == raw, rendered

    def test_to_heatpump_passes_through_int(self):
        assert self.TimeOfDay2.to_heatpump(0x01FE012C) == 0x01FE012C

    def test_to_heatpump_rejects_anything_else(self):
        assert self.TimeOfDay2.to_heatpump(None) is None
        assert self.TimeOfDay2.to_heatpump(1.5) is None
        assert self.TimeOfDay2.to_heatpump("05:00") is None
        assert self.TimeOfDay2.to_heatpump("05:00-08:30-09:00") is None
        assert self.TimeOfDay2.to_heatpump("5-8") is None

    def test_to_heatpump_rejects_a_half_outside_the_day(self):
        """A start past 65535 minutes would spill into the end field."""
        assert self.TimeOfDay2.to_heatpump("24:00-08:30") is None
        assert self.TimeOfDay2.to_heatpump("05:00-24:00") is None
        assert self.TimeOfDay2.to_heatpump("1092:15-05:00") is None
        assert self.TimeOfDay2.to_heatpump("23:59-23:59") == (1439 << 16) | 1439

    def test_roundtrip(self):
        for raw, _ in self._SAMPLED:
            assert (
                self.TimeOfDay2.to_heatpump(self.TimeOfDay2.from_heatpump(raw)) == raw
            )


class TestSilenceTimerParameters:
    """1087-1113: the inverter silent-mode switch, selector and windows.

    Names and types follow upstream `main`. The corpus has the switch and
    the selector at 0 everywhere; pump 340716_0104 (V3.92.1) holds
    27526320 = 0x01A404B0 in 1093 and 1096 - a 20:00-07:00 window with
    the raw value intact, the one exact confirmation of the TimeOfDay2
    packing. The selector's codes are unsampled: if a unit reports one
    outside 0-2 the unknown-code warning surfaces it, as it did for 895.
    """

    def _applied(self):
        from luxtronik.parameters import Parameters

        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        return Parameters.parameters

    def test_silent_mode_switch(self):
        from custom_components.luxtronik2.lux_overrides import OnOffMode

        switch = self._applied()[1087]
        assert switch.name == "SILENT_MODE"
        assert isinstance(switch, OnOffMode)
        assert switch.from_heatpump(0) == "off"
        assert switch.from_heatpump(1) == "on"
        assert switch.to_heatpump("on") == 1
        # Unknown codes stay visible rather than collapsing into None.
        assert switch.from_heatpump(2) == 2

    def test_silence_program_selector(self):
        from custom_components.luxtronik2.lux_overrides import TimerProgram

        selector = self._applied()[1092]
        assert selector.name == "ID_Einst_SuSilence"
        assert isinstance(selector, TimerProgram)
        assert selector.from_heatpump(0) == "week"

    def test_silence_windows_are_packed(self):
        from custom_components.luxtronik2.lux_overrides import TimeOfDay2

        parameters = self._applied()
        for index in range(21):
            parameter = parameters[1093 + index]
            assert parameter.name == f"ID_Einst_SilenceTimer_{index}", index
            assert isinstance(parameter, TimeOfDay2), index
        assert parameters[1093].from_heatpump(27526320) == "20:00-07:00"
        assert not isinstance(parameters[1114], TimeOfDay2)


class TestUtcTimestamp:
    """Epoch registers rendered as an aware UTC datetime, 0 meaning "never".

    The library's `Timestamp` returns a naive local-time datetime and maps 0
    to the epoch itself; neither works for a TIMESTAMP-class sensor.
    """

    from custom_components.luxtronik2.lux_overrides import UtcTimestamp

    def test_zero_is_none(self):
        assert self.UtcTimestamp.from_heatpump(0) is None

    def test_epoch_becomes_an_aware_utc_datetime(self):
        from datetime import UTC, datetime

        value = self.UtcTimestamp.from_heatpump(1753190960)
        assert value == datetime(2025, 7, 22, 13, 29, 20, tzinfo=UTC)
        assert value.tzinfo is UTC

    def test_non_int_is_none(self):
        assert self.UtcTimestamp.from_heatpump(None) is None
        assert self.UtcTimestamp.from_heatpump("1753190960") is None

    def test_to_heatpump_roundtrips(self):
        from datetime import UTC, datetime

        assert (
            self.UtcTimestamp.to_heatpump(datetime(2025, 7, 22, 13, 29, 20, tzinfo=UTC))
            == 1753190960
        )
        assert self.UtcTimestamp.to_heatpump(1753190960) == 1753190960
        assert self.UtcTimestamp.to_heatpump(None) is None

    def test_registered_on_parameter_1119(self):
        from luxtronik.parameters import Parameters

        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        parameter = Parameters.parameters[1119]
        assert parameter.name == "LAST_DEFROST_TIMESTAMP"
        assert isinstance(parameter, self.UtcTimestamp)
        assert parameter.writeable is False


class TestFrequencyAutomatic:
    from custom_components.luxtronik2.lux_overrides import FrequencyAutomatic

    converter = FrequencyAutomatic("ID_Einst_P155_DHW_Freq", True)

    def test_from_heatpump_zero_is_automatic(self):
        assert self.converter.from_heatpump(0) == 0

    def test_from_heatpump_maps_1_to_20hz(self):
        assert self.converter.from_heatpump(1) == 20

    def test_from_heatpump_maps_101_to_120hz(self):
        assert self.converter.from_heatpump(101) == 120

    def test_to_heatpump_zero_stays_zero(self):
        assert self.converter.to_heatpump(0) == 0

    def test_to_heatpump_maps_20hz_to_1(self):
        assert self.converter.to_heatpump(20) == 1

    def test_to_heatpump_maps_120hz_to_101(self):
        assert self.converter.to_heatpump(120) == 101

    def test_roundtrip_45hz(self):
        raw = self.converter.to_heatpump(45)
        assert self.converter.from_heatpump(raw) == 45


@pytest.fixture
def restore_parse():
    """Both parse patches are installed process-wide and guarded by a module
    flag, so the flag has to travel with the function it guards: put parse
    back without resetting the flag and every later call returns at the guard,
    leaving the patch permanently uninstalled."""
    # These tests parse; keep the values off the dicts all instances share.
    lux_overrides.isolate_instance_data()
    originals = {cls: cls.parse for cls in (Parameters, Calculations, Visibilities)}
    flags = (
        lux_overrides._PARSE_COUNTS_RECORDED,
        lux_overrides._UNKNOWN_VISIBILITY_NAMES_FIXED,
    )
    lux_overrides._PARSE_COUNTS_RECORDED = False
    lux_overrides._UNKNOWN_VISIBILITY_NAMES_FIXED = False
    yield
    for cls, parse in originals.items():
        cls.parse = parse
    (
        lux_overrides._PARSE_COUNTS_RECORDED,
        lux_overrides._UNKNOWN_VISIBILITY_NAMES_FIXED,
    ) = flags


class TestRecordParsedBlockLengths:
    def test_records_block_length_for_each_group(self, restore_parse):
        lux_overrides.record_parsed_block_lengths()

        params = Parameters()
        params.parse([0] * 1126)
        assert getattr(params, PARSED_COUNT_ATTR) == 1126

        calcs = Calculations()
        calcs.parse([0] * 260)
        assert getattr(calcs, PARSED_COUNT_ATTR) == 260

        vis = Visibilities()
        vis.parse([0] * 355)
        assert getattr(vis, PARSED_COUNT_ATTR) == 355

    def test_values_still_parse(self, restore_parse):
        """The wrapper must not swallow the original parse behaviour."""
        lux_overrides.record_parsed_block_lengths()
        params = Parameters()
        params.parse([7] * 1126)
        assert params.parameters[0].value is not None

    def test_is_idempotent(self, restore_parse):
        """Calling twice must not double-wrap or change the recorded count."""
        lux_overrides.record_parsed_block_lengths()
        lux_overrides.record_parsed_block_lengths()
        params = Parameters()
        params.parse([0] * 42)
        assert getattr(params, PARSED_COUNT_ATTR) == 42

    def test_attribute_absent_before_parse(self, restore_parse):
        """A freshly built instance has no count until it has parsed."""
        lux_overrides.record_parsed_block_lengths()
        assert getattr(Parameters(), PARSED_COUNT_ATTR, None) is None


class TestInventedParameterNames:
    """Every name invented here has to be reachable by the write service."""

    def test_every_invented_name_is_writable(self):
        """const.py documents this as a rule to be kept by hand, so a new
        override with a custom name silently loses the ability to be written
        until someone remembers the second edit. The names that upstream
        supplies all start with ID_ or Unknown_Parameter_ and are covered by
        prefixes already; only the invented ones need checking.
        """
        invented = {
            datatype.name
            for datatype in lux_overrides.parameters_to_add_update.values()
            if datatype.writeable
            and not datatype.name.startswith(("ID_", "Unknown_Parameter_"))
        }
        assert invented
        unreachable = {
            name
            for name in invented
            if not name.startswith(WRITABLE_PARAMETER_PREFIXES)
        }
        assert unreachable == set()


class TestSmartGridTemperatureOffsets:
    """Parameters 1120-1122, the Smart Grid offsets of #765.

    Upstream leaves all three as `Unknown_Parameter_112x` / `Unknown` and
    marks them non-writeable; this integration renames them, types them as
    Kelvin deltas and writes them, so the mapping is pinned here.

    Evidence for the mapping: the reporter's A/B test on an LWC407 moved
    -2.0/+2.0/+2.0 K to -1.5/+2.5/+5.0 K and the registers followed
    (-20/20/20 -> -15/25/50); the HMD2 manual (83055600 rev d, p.43) lists
    exactly these three settings with those defaults; and across 29 pumps in
    the diagnostics corpus every unit at factory default reads -20/20/20
    while every deviation sits on a unit with Smart Grid switched on.
    """

    def test_parameters_are_named_and_kelvin_typed(self):
        lux_overrides.update_Luxtronik_Parameters()

        for index, name in (
            (1120, "SMART_GRID_HEATING_REDUCTION"),
            (1121, "SMART_GRID_HEATING_INCREASE"),
            (1122, "SMART_GRID_DHW_INCREASE"),
        ):
            assert Parameters.parameters[index].name == name
            assert isinstance(Parameters.parameters[index], Kelvin)

    def test_reduction_scales_a_negative_raw_value(self):
        """The reduction is the only negative-valued parameter this
        integration writes, and the manual's range reaches -25 K.
        """
        lux_overrides.update_Luxtronik_Parameters()
        reduction = Parameters.parameters[1120]

        assert reduction.from_heatpump(-20) == -2.0
        assert reduction.from_heatpump(-250) == -25.0
        assert reduction.to_heatpump(-25.0) == -250
        assert reduction.to_heatpump(-0.5) == -5

    def test_increases_scale_by_tenths(self):
        lux_overrides.update_Luxtronik_Parameters()

        assert Parameters.parameters[1121].from_heatpump(50) == 5.0
        assert Parameters.parameters[1121].to_heatpump(5.0) == 50
        assert Parameters.parameters[1122].from_heatpump(100) == 10.0
        assert Parameters.parameters[1122].to_heatpump(10.0) == 100


class TestOffsetMenuAndShiParameters:
    """Parameters 1161 and 1187-1198, named from the V3.92.3 firmware analysis.

    Source: Bankaifan/ha-luxtronik-shi, docs/firmware-3.92.3-shi-full-analysis.md
    §3.1 - firmware t1 IDs are python-luxtronik parameter indices; 1161 is the
    "Enable SHI" menu setting and 0x4a3-0x4ae the decrease/increase pairs of
    the controller's "Offsets" menu (-20..+20 K in 0.1 K, step 0.5 K).
    The corpus corroborates the within-pair order and the tenths scaling:
    every unit that returns the block reads -20 on each odd (decrease) and
    +20 on each even (increase) index, the -2.0/+2.0 K factory default. The
    per-circuit assignment rests on the firmware analysis alone.

    All 13 were writable through write_parameter under their auto-created
    Unknown_Parameter_* names, so the rename keeps them writable.
    """

    OFFSETS = (
        (1187, "OFFSET_HEATING_GENERAL_DECREASE"),
        (1188, "OFFSET_HEATING_GENERAL_INCREASE"),
        (1189, "OFFSET_HEATING_DECREASE"),
        (1190, "OFFSET_HEATING_INCREASE"),
        (1191, "OFFSET_MK1_DECREASE"),
        (1192, "OFFSET_MK1_INCREASE"),
        (1193, "OFFSET_MK2_DECREASE"),
        (1194, "OFFSET_MK2_INCREASE"),
        (1195, "OFFSET_MK3_DECREASE"),
        (1196, "OFFSET_MK3_INCREASE"),
        (1197, "OFFSET_DHW_DECREASE"),
        (1198, "OFFSET_DHW_INCREASE"),
    )

    def test_offsets_are_named_kelvin(self):
        lux_overrides.update_Luxtronik_Parameters()

        for index, name in self.OFFSETS:
            parameter = Parameters.parameters[index]
            assert parameter.name == name
            assert isinstance(parameter, Kelvin)

    def test_write_service_accepts_the_new_names(self):
        """The client runs with safe=False, so the prefix whitelist - not the
        datatype's writeable flag - is what decides whether write_parameter
        reaches these registers."""
        for name in ("SHI_ENABLE", *(name for _, name in self.OFFSETS)):
            assert name.startswith(WRITABLE_PARAMETER_PREFIXES), name

    def test_offsets_scale_the_factory_defaults(self):
        lux_overrides.update_Luxtronik_Parameters()

        assert Parameters.parameters[1187].from_heatpump(-20) == -2.0
        assert Parameters.parameters[1198].from_heatpump(20) == 2.0
        assert Parameters.parameters[1189].from_heatpump(-200) == -20.0

    def test_enable_shi_is_renamed_only(self):
        """The raw codes 0/1/2 seen in the corpus are not mapped to the
        firmware's ModbusTCP/myUplink/both options by any evidence, so no
        selection datatype is claimed."""
        lux_overrides.update_Luxtronik_Parameters()
        parameter = Parameters.parameters[1161]

        assert parameter.name == "SHI_ENABLE"
        assert type(parameter) is Unknown


class TestUpstreamMaxDefinedIndex:
    def test_pins_the_installed_library_range(self):
        """The absence rule only fires above this index, so an upstream bump must
        be a deliberate, reviewed change - not a silent behaviour shift."""
        assert lux_overrides.UPSTREAM_MAX_DEFINED_INDEX[CONF_PARAMETERS] == 1125
        assert lux_overrides.UPSTREAM_MAX_DEFINED_INDEX[CONF_CALCULATIONS] == 259
        assert lux_overrides.UPSTREAM_MAX_DEFINED_INDEX[CONF_VISIBILITIES] == 354

    def test_short_block_suppresses_only_override_added_indices(self, restore_parse):
        """The presence rule against real library objects, not positional fakes.

        Every other presence test runs on conftest's FakeSensorGroup, whose index
        is positional. A real Parameters carries the sparse override-added keys
        (1136..1179) and the real 1125 threshold, which is the only place the
        confinement clause can actually be exercised.
        """
        lux_overrides.update_Luxtronik_Parameters()
        lux_overrides.isolate_instance_data()
        lux_overrides.record_parsed_block_lengths()
        short = Parameters()
        short.parse([0] * 1126)
        data = LuxtronikCoordinatorData(short, Parameters(), Parameters())
        assert (
            key_exists(data, "parameters.SECOND_HEAT_GENERATOR_AMOUNT_COUNTER") is False
        )
        assert key_exists(data, "parameters.ELECTRICAL_POWER_LIMIT_VALUE") is False
        assert key_exists(data, "parameters.ID_Waermemenge_ZWE") is True
        assert key_exists(data, f"parameters.{short.parameters[1125].name}") is True

    def test_every_override_only_parameter_sits_above_the_range(self):
        """The 28 indices that exist only because of lux_overrides are exactly the
        ones the absence rule must be able to reach."""
        upstream_max = lux_overrides.UPSTREAM_MAX_DEFINED_INDEX[CONF_PARAMETERS]
        override_only = {
            index
            for index in lux_overrides.parameters_to_add_update
            if index > upstream_max
        }
        assert override_only == {
            1135,
            1136,
            1137,
            1138,
            1139,
            1140,
            1146,
            1147,
            1148,
            1158,
            1159,
            1161,
            1175,
            1176,
            1177,
            1179,
            *range(1187, 1199),
        }


@pytest.fixture
def restore_selection_base():
    """warn_on_unknown_selection_codes patches the library class process-wide."""
    from luxtronik.datatypes import SelectionBase

    original = SelectionBase.from_heatpump
    flag = lux_overrides._UNKNOWN_CODE_WARNING_INSTALLED
    reported = set(lux_overrides._REPORTED_UNKNOWN_CODES)
    lux_overrides._UNKNOWN_CODE_WARNING_INSTALLED = False
    lux_overrides._REPORTED_UNKNOWN_CODES.clear()
    yield
    SelectionBase.from_heatpump = original
    lux_overrides._UNKNOWN_CODE_WARNING_INSTALLED = flag
    lux_overrides._REPORTED_UNKNOWN_CODES.clear()
    lux_overrides._REPORTED_UNKNOWN_CODES.update(reported)


class TestUnknownSelectionCodeWarning:
    def test_warns_with_register_name_and_raw_code(
        self, restore_selection_base, caplog
    ):
        lux_overrides.warn_on_unknown_selection_codes()
        item = HeatpumpCode("ID_WEB_Code_WP_akt")
        assert item.from_heatpump(9999) is None
        assert "ID_WEB_Code_WP_akt" in caplog.text
        assert "9999" in caplog.text
        assert "HeatpumpCode" in caplog.text
        assert "github.com/BenPru/luxtronik/issues" in caplog.text

    def test_warns_only_once_per_code(self, restore_selection_base, caplog):
        lux_overrides.warn_on_unknown_selection_codes()
        item = HeatpumpCode("ID_WEB_Code_WP_akt")
        item.from_heatpump(9999)
        item.from_heatpump(9999)
        assert caplog.text.count("9999") == 1

    def test_known_code_does_not_warn(self, restore_selection_base, caplog):
        lux_overrides.warn_on_unknown_selection_codes()
        item = HeatpumpCode("ID_WEB_Code_WP_akt")
        assert item.from_heatpump(0) is not None
        assert caplog.text == ""

    def test_empty_slot_sentinel_does_not_warn(self, restore_selection_base, caplog):
        """BivalenceLevel's table starts at 1, so raw 0 means 'no entry' - not unknown."""
        lux_overrides.warn_on_unknown_selection_codes()
        assert BivalenceLevel("ID_WEB_BIV_Stufe_akt").from_heatpump(0) is None
        assert caplog.text == ""

    def test_ventilation_selector_without_module_does_not_warn(
        self, restore_selection_base, caplog
    ):
        """P895 reads 0 on every unit without a ventilation module (#789)."""
        from custom_components.luxtronik2.lux_overrides import (
            VentilationTimerProgram,
        )

        lux_overrides.warn_on_unknown_selection_codes()
        selector = VentilationTimerProgram("ID_Einst_SuLuf_akt")
        assert selector.from_heatpump(0) is None
        assert caplog.text == ""
        # A module unit on a code outside 3-5 must still ask to be reported.
        assert selector.from_heatpump(6) is None
        assert "ID_Einst_SuLuf_akt" in caplog.text


class TestSwitchoffCodes:
    def test_table_matches_switchoff_reason_translations(self):
        """The library table and the sensor's own translations must agree."""
        lux_overrides.update_Luxtronik_SwitchoffCodes()
        item = SwitchoffFile("ID_WEB_Switchoff_file_Nr0")
        assert item.from_heatpump(0) == "heatpump error"
        assert item.from_heatpump(3) == "evu lock"
        assert item.from_heatpump(11) == "flow rate"
        assert item.from_heatpump(25) == "restart"
        assert item.from_heatpump(26) == "maximum return temperature increase"
        assert item.from_heatpump(27) == "maximum flow temperature"

    def test_every_code_is_named_and_translated(self):
        """The library table, the enum and en.json must describe the same codes."""
        import json
        from pathlib import Path

        lux_overrides.update_Luxtronik_SwitchoffCodes()
        translations = json.loads(
            (
                Path(__file__).resolve().parent.parent
                / "custom_components"
                / "luxtronik2"
                / "translations"
                / "en.json"
            ).read_text(encoding="utf-8")
        )
        states = translations["entity"]["sensor"]["switchoff_reason"]["state"]

        for code in SwitchoffFile("").codes:
            assert code in {e.value for e in LuxSwitchoffReason}, code
            assert str(code) in states, code

    def test_still_reports_codes_outside_the_known_table(
        self, restore_selection_base, caplog
    ):
        """Codes past the observed ones stay undocumented - keep asking for reports."""
        lux_overrides.update_Luxtronik_SwitchoffCodes()
        lux_overrides.warn_on_unknown_selection_codes()
        assert SwitchoffFile("ID_WEB_Switchoff_file_Nr1").from_heatpump(28) is None
        assert "28" in caplog.text

    def test_nonzero_unknown_on_sentinel_class_still_warns(
        self, restore_selection_base, caplog
    ):
        lux_overrides.warn_on_unknown_selection_codes()
        assert SwitchoffFile("ID_WEB_Switchoff_file_Nr0").from_heatpump(42) is None
        assert "42" in caplog.text

    def test_is_idempotent(self, restore_selection_base, caplog):
        lux_overrides.warn_on_unknown_selection_codes()
        lux_overrides.warn_on_unknown_selection_codes()
        HeatpumpCode("ID_WEB_Code_WP_akt").from_heatpump(9999)
        assert caplog.text.count("9999") == 1


class TestTimerScheduleDatatypeCoverage:
    """Both timer-program parameter blocks must get their datatypes.

    The heating/DHW/pool block is contiguous at 162-667, but the ventilation
    block sits apart at 895-955 and was not covered at all, so every
    ventilation time decoded as a raw seconds integer.
    """

    def _applied(self):
        from luxtronik.parameters import Parameters

        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        return Parameters.parameters

    def test_ventilation_selector_has_its_own_code_table(self):
        """P895 is offset by 3 from the other circuits (#789).

        A controller with a ventilation module reports 3 for week, 4 for 5+2
        and 5 for days (read off the Lueftung -> Zeitschaltprogramm menu);
        the heating and DHW selectors report 0, 1 and 2 for the same shapes.
        """
        from custom_components.luxtronik2.lux_overrides import (
            TimerProgram,
            VentilationTimerProgram,
        )

        selector = self._applied()[895]
        assert isinstance(selector, VentilationTimerProgram)
        assert not isinstance(selector, TimerProgram)
        assert selector.from_heatpump(3) == "week"
        assert selector.from_heatpump(4) == "5+2"
        assert selector.from_heatpump(5) == "days"
        assert selector.to_heatpump("week") == 3
        assert selector.to_heatpump("5+2") == 4
        assert selector.to_heatpump("days") == 5

    def test_ventilation_selector_reads_zero_as_no_module(self):
        """Every sampled unit without a module reports 0; that is not a shape.

        0 must decode to None without tripping the unknown-code warning,
        which skips raw 0 only when the table has no entry for it.
        """
        selector = self._applied()[895]
        assert 0 not in selector.codes
        assert selector.from_heatpump(0) is None

    def test_pool_selector_is_a_time_of_day(self):
        """P607 is a time slot, not a mode selector (#789).

        Three units (V3.86.1, V3.90.1, V3.92.3) report 23400/25200/27000
        there - 06:30/07:00/07:30 - each followed by an end time in 608. The
        upstream name ``ID_Einst_SuSwb_akt`` is a guess; nothing reads it.
        """
        from custom_components.luxtronik2.lux_overrides import TimeOfDay

        assert isinstance(self._applied()[607], TimeOfDay)
        assert self._applied()[607].from_heatpump(27000) == "07:30"

    def test_ventilation_times_are_packed_windows(self):
        """896-955 hold a whole start-end window per register (#789).

        The first unit with a live ventilation module rendered them as
        "9284:21" under `TimeOfDay`; decoded as two 16-bit minute-of-day
        halves the same registers read 05:00-08:30 and so on.
        """
        from custom_components.luxtronik2.lux_overrides import TimeOfDay2

        parameters = self._applied()
        for number in (896, 925, 926, 955):
            assert isinstance(parameters[number], TimeOfDay2), number
        assert parameters[896].from_heatpump(0x01FE012C) == "05:00-08:30"

    def test_heating_block_is_still_covered(self):
        from custom_components.luxtronik2.lux_overrides import (
            TimeOfDay,
            TimerProgram,
        )

        parameters = self._applied()
        assert isinstance(parameters[222], TimerProgram)
        for number in (223, 282):
            assert isinstance(parameters[number], TimeOfDay), number

    def test_mixing_circuit_3_block_is_covered(self):
        """788-848 is the Mk3 circuit, apart from the 162-667 run.

        Same selector + WO/25/TG shape as the others (upstream `main` types
        it that way); two corpus units carry 34200 / 18000 (09:30 / 05:00)
        in 789, the rest hold 0.
        """
        from custom_components.luxtronik2.lux_overrides import (
            TimeOfDay,
            TimerProgram,
        )

        parameters = self._applied()
        selector = parameters[788]
        assert selector.name == "ID_Einst_SuMk3_akt2"
        assert isinstance(selector, TimerProgram)
        assert selector.from_heatpump(0) == "week"
        for number in (789, 848):
            assert isinstance(parameters[number], TimeOfDay), number
        assert parameters[789].name == "ID_Einst_SuMk3Wo_zeit_0_0"
        assert parameters[789].from_heatpump(34200) == "09:30"
        assert parameters[848].name == "ID_Einst_SuMk3Tg_zeit_2_13"
        # The block is 788-848: 787 (ID_SU_FstdMK3) and 849
        # (ID_Ba_Hz_MK3_saved) are not schedule registers.
        assert not isinstance(parameters[787], TimeOfDay | TimerProgram)
        assert not isinstance(parameters[849], TimeOfDay | TimerProgram)


class TestUpstreamCelsiusParameters:
    """Six limit temperatures upstream `main` types as Celsius (tenths).

    All 30 corpus units store plausible tenths (84 at 650-700, 87 at
    350-650, 91 at 350-450, 92 at -200/-220, 94 at 1150-1400, 96 at 500
    everywhere), which also matches the setting each one names.
    """

    _EXPECTED = {
        84: ("ID_Sollwert_TLG_max", 700, 70.0),
        87: ("ID_Einst_TRBegr_akt", 560, 56.0),
        91: ("ID_Einst_TAmax_akt", 350, 35.0),
        92: ("ID_Einst_TAmin_akt", -200, -20.0),
        94: ("ID_Einst_THGmax_akt", 1150, 115.0),
        96: ("ID_Einst_TV2VDBW_akt", 500, 50.0),
    }

    def test_are_celsius_in_tenths(self):
        from luxtronik.datatypes import Celsius
        from luxtronik.parameters import Parameters

        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        for number, (name, raw, value) in self._EXPECTED.items():
            parameter = Parameters.parameters[number]
            assert parameter.name == name, number
            assert isinstance(parameter, Celsius), number
            assert parameter.from_heatpump(raw) == value, number


class TestUpstreamCounterParameters:
    """Operating-time counters and the heat-quantity date, typed as upstream
    `main` does. Nothing in the integration reads these registers (the
    sensors use the calculation mirrors 56-66); this only makes diagnostics
    dumps readable.
    """

    _SECONDS = {
        668: "ID_Zaehler_BetrZeitWP",
        669: "ID_Zaehler_BetrZeitVD1",
        670: "ID_Zaehler_BetrZeitVD2",
        671: "ID_Zaehler_BetrZeitZWE1",
        672: "ID_Zaehler_BetrZeitZWE2",
        673: "ID_Zaehler_BetrZeitZWE3",
        728: "ID_Zaehler_BetrZeitHz",
        729: "ID_Zaehler_BetrZeitBW",
        730: "ID_Zaehler_BetrZeitKue",
        859: "ID_Zaehler_BetrZeitSW",
    }

    def _applied(self):
        from luxtronik.parameters import Parameters

        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        return Parameters.parameters

    def test_operating_time_counters_are_seconds(self):
        from luxtronik.datatypes import Seconds

        parameters = self._applied()
        for number, name in self._SECONDS.items():
            assert parameters[number].name == name, number
            assert isinstance(parameters[number], Seconds), number
        # 60515833 s on one corpus unit, i.e. about 700 days of runtime.
        assert parameters[668].from_heatpump(60515833) == 60515833

    def test_heat_quantity_date_is_a_timestamp(self):
        from datetime import date, datetime

        from luxtronik.datatypes import Timestamp

        parameter = self._applied()[880]
        assert parameter.name == "ID_Waermemenge_Datum"
        assert isinstance(parameter, Timestamp)
        # Eight corpus units sit on the 2018-01-01 factory default
        # (01:00 UTC; the library renders it in the host's local zone).
        rendered = parameter.from_heatpump(1514768400)
        assert isinstance(rendered, datetime)
        assert rendered.date() in (date(2017, 12, 31), date(2018, 1, 1))


class TestSmartGridMode:
    """P1030 is a four-option mode selector, so it needs a real datatype.

    Left as Unknown it has no to_heatpump conversion, and Luxtronik.write
    discards every queued value that is not an int - so the select wrote
    nothing at all and then failed its write confirmation.
    """

    def _datatype(self):
        lux_overrides.update_Luxtronik_HeatpumpCodes()
        lux_overrides.update_Luxtronik_Parameters()
        return Parameters.parameters[1030]

    def test_registered_on_parameter_1030(self):
        assert type(self._datatype()).__name__ == "SmartGridMode"

    def test_writes_an_int(self):
        raw = self._datatype().to_heatpump("sg_1_1")
        assert raw == 3
        assert isinstance(raw, int)

    def test_reads_the_menu_entry(self):
        assert self._datatype().from_heatpump(3) == "sg_1_1"
        assert self._datatype().from_heatpump(0) == "off"

    def test_a_raw_code_stays_writable_for_the_write_service(self):
        """luxtronik2.write passes the number the user typed. Before this
        parameter had a datatype it was written as-is; a SelectionBase that
        only knows names would queue None, which Luxtronik.write discards -
        and the write confirmation then raises at the user.
        """
        raw = self._datatype().to_heatpump(3)
        assert raw == 3
        assert isinstance(raw, int)

    def test_an_undocumented_code_passes_through_instead_of_reading_none(self):
        """None already means "the controller never sent this register", and
        for parameter 1030 nothing can tell those two apart afterwards. A
        firmware with a fifth mode must not read as an absent register."""
        assert self._datatype().from_heatpump(4) == 4


class TestHeatingCircuitControlMode:
    """P0103 has the same defect as P1030 had: an Unknown parameter driven by
    a select, so selecting a mode queued a string and wrote nothing."""

    def _datatype(self):
        lux_overrides.update_Luxtronik_HeatpumpCodes()
        lux_overrides.update_Luxtronik_Parameters()
        return Parameters.parameters[103]

    def test_writes_an_int(self):
        raw = self._datatype().to_heatpump("fixed_temperature")
        assert raw == 1
        assert isinstance(raw, int)

    def test_a_raw_code_stays_writable_for_the_write_service(self):
        assert self._datatype().to_heatpump(1) == 1

    def test_reads_the_named_mode(self):
        """The raw digits carried no meaning in the state; the names the
        integration already had in LuxHeatingControlModeTypes do."""
        assert self._datatype().from_heatpump(0) == "heating_curve_control"
        assert self._datatype().from_heatpump(1) == "fixed_temperature"
        assert self._datatype().from_heatpump(2) == "analog_in"


class TestCalculationNamesFollowUpstreamMain:
    """The pinned 0.3.14 leaves calculations 236-240/242/243 unnamed and
    calls 241 Circulation_Pump. Upstream main has since named all eight, and
    lists Circulation_Pump only as an alias of HUP_PWM. Renaming them here
    keeps const.py readable and makes the eventual library bump a no-op for
    these registers - two diagnostics dumps in the corpus already came from
    an installation carrying the newer names.

    The rename must not change how a value is read: the datatypes stay the
    ones 0.3.14 ships, so the descriptions keep supplying their own scaling.
    """

    RENAMED = {
        236: "ID_WEB_Freq_VD_Soll",
        237: "ID_WEB_Freq_VD_Min",
        238: "ID_WEB_Freq_VD_Max",
        239: "VBO_Temp_Spread_Soll",
        240: "VBO_Temp_Spread_Ist",
        241: "HUP_PWM",
        242: "HUP_Temp_Spread_Soll",
        243: "HUP_Temp_Spread_Ist",
    }

    def test_calculations_carry_the_upstream_names(self):
        lux_overrides.update_Luxtronik_Parameters()
        for index, name in self.RENAMED.items():
            assert Calculations.calculations[index].name == name

    def test_rename_keeps_the_pinned_datatypes(self):
        """Percent2 and Unknown are both pass-throughs - a value read before
        the rename reads the same after it."""
        lux_overrides.update_Luxtronik_Parameters()
        for index in (232, 233, 236, 237, 238, 239, 240, 242, 243, 249, 250):
            assert isinstance(Calculations.calculations[index], Unknown)
        assert isinstance(Calculations.calculations[241], Percent2)
        assert Calculations.calculations[241].from_heatpump(46) == 46
        assert Calculations.calculations[243].from_heatpump(37) == 37

    def test_the_const_keys_resolve_to_a_real_register(self):
        """The names in const.py and the names in the patched library are
        the same string, which is what key_exists() matches on."""
        lux_overrides.update_Luxtronik_Parameters()
        calculations = Calculations()
        for key in (
            LC.C0232_EVAPORATION_TEMPERATURE,
            LC.C0233_CONDENSATION_TEMPERATURE,
            LC.C0236_COMPRESSOR_SPEED_TARGET,
            LC.C0238_COMPRESSOR_FREQUENCY_MAX,
            LC.C0239_PUMP_FLOW_DELTA_TARGET,
            LC.C0240_PUMP_FLOW_DELTA,
            LC.C0241_CIRCULATION_PUMP_PWM,
            LC.C0242_CIRCULATION_PUMP_DELTA_TARGET,
            LC.C0243_CIRCULATION_PUMP_DELTA,
            LC.C0249_LIQUID_LINE_TEMPERATURE_1,
            LC.C0250_LIQUID_LINE_TEMPERATURE_2,
        ):
            assert calculations.get(str(key).split(".", 1)[1]) is not None


class TestUnknownVisibilityNames:
    """0.3.14's Visibilities.parse() names every index past its table
    `Unknown_Parameter_<index>` - a copy-paste from parameters.py, where that
    prefix is right. Inside the table the same library already uses
    `Unknown_Visibility_<index>` (30 such entries), and upstream main uses it
    for the generated ones too, so the parameter prefix is simply wrong.

    It matters beyond tidiness: controllers routinely return 400 visibilities
    (46 of the 80 diagnostics dumps do), so indices 355+ are generated on most
    units, and a key like V0357 has to spell the placeholder exactly.
    """

    LONG_BLOCK = [0] * 401

    def _parsed(self):
        """Callers take the restore_parse fixture; this installs the patch."""
        lux_overrides.update_Luxtronik_Parameters()
        lux_overrides.isolate_instance_data()
        lux_overrides.name_unknown_visibilities_correctly()
        visibilities = Visibilities()
        visibilities.parse(self.LONG_BLOCK)
        return visibilities

    def test_generated_names_use_the_visibility_prefix(self, restore_parse):
        visibilities = self._parsed()
        assert visibilities.visibilities[357].name == "Unknown_Visibility_357"
        assert visibilities.get("Unknown_Visibility_357") is not None

    def test_no_generated_name_keeps_the_parameter_prefix(self, restore_parse):
        visibilities = self._parsed()
        stale = [
            index
            for index, visibility in visibilities.visibilities.items()
            if visibility.name.startswith("Unknown_Parameter_")
        ]
        assert not stale

    def test_named_and_in_table_placeholders_are_untouched(self, restore_parse):
        """Only the generated names are rewritten - the library's own
        Unknown_Visibility_* entries and every real name stay as they are."""
        visibilities = self._parsed()
        assert visibilities.visibilities[5].name == "ID_Visi_Kuhlung"
        assert visibilities.visibilities[325].name == "Unknown_Visibility_325"

    def test_parameters_keep_their_own_prefix(self, restore_parse):
        """Unknown_Parameter_<index> is correct for parameters; the rename
        must not follow the patch onto the other two classes."""
        lux_overrides.update_Luxtronik_Parameters()
        lux_overrides.isolate_instance_data()
        lux_overrides.name_unknown_visibilities_correctly()
        parameters = Parameters()
        parameters.parse([0] * 1200)
        assert parameters.parameters[1150].name == "Unknown_Parameter_1150"

    def test_applying_twice_installs_one_wrapper(self, restore_parse):
        """Asserted on the patch, not on its output: the rewrite is
        idempotent, so even a stacked wrapper produces the right name and
        would never show up in a parsed value."""
        lux_overrides.name_unknown_visibilities_correctly()
        installed = Visibilities.parse
        lux_overrides.name_unknown_visibilities_correctly()
        assert Visibilities.parse is installed
