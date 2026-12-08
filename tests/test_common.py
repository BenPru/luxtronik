"""Tests for custom_components.luxtronik2.common."""

from __future__ import annotations

import importlib
from unittest.mock import AsyncMock, MagicMock

from homeassistant.const import Platform
import pytest

from conftest import make_coordinator_data
from custom_components.luxtronik2.common import (
    async_get_mac_address,
    entity_unique_id,
    evu2_manual_input_required,
    get_sensor_data,
    key_exists,
    normalize_sensor_value,
    normalize_write_value,
    read_smart_grid_inputs,
    register_beyond_block,
    smart_grid_enabled,
    smart_grid_mode,
    smart_grid_status,
    state_as_number_or_none,
)
from custom_components.luxtronik2.const import (
    PLATFORMS,
    LuxCalculation as LC,
    LuxOperationMode,
    LuxSmartGridStatus,
    LuxStatus1Option,
    LuxStatus3Option,
    SensorKey,
)

# ===========================================================================
# entity_unique_id
# ===========================================================================


class TestEntityUniqueId:
    @pytest.mark.parametrize("platform", PLATFORMS)
    def test_entity_unique_id_matches_each_platforms_entity_id_format(self, platform):
        """The unique id doubles as the default entity id HA would assign."""
        module = importlib.import_module(f"homeassistant.components.{platform}")
        assert entity_unique_id(
            platform, "luxtronik2", "x"
        ) == module.ENTITY_ID_FORMAT.format("luxtronik2_x")

    def test_entity_unique_id_formats_enum_keys_by_value(self):
        assert (
            entity_unique_id(Platform.SENSOR, "lux", SensorKey.PUMP_FREQUENCY)
            == "sensor.lux_pump_frequency"
        )


# ===========================================================================
# key_exists
# ===========================================================================


class TestKeyExists:
    def test_existing_parameter(self):
        data = make_coordinator_data(parameters={"ID_Ba_Hz_akt": "Automatic"})
        assert key_exists(data, "parameters.ID_Ba_Hz_akt") is True

    def test_existing_calculation(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TVL": 30.0})
        assert key_exists(data, "calculations.ID_WEB_Temperatur_TVL") is True

    def test_existing_visibility(self):
        data = make_coordinator_data(visibilities={"ID_Visi_Solar": 0})
        assert key_exists(data, "visibilities.ID_Visi_Solar") is True

    def test_missing_key(self):
        data = make_coordinator_data()
        assert key_exists(data, "parameters.nonexistent") is False

    def test_unset_key(self):
        data = make_coordinator_data()
        assert key_exists(data, LC.UNSET) is False

    def test_none_key(self):
        data = make_coordinator_data()
        assert key_exists(data, None) is False

    def test_empty_string_key(self):
        data = make_coordinator_data()
        assert key_exists(data, "") is False

    def test_key_without_dot(self):
        data = make_coordinator_data()
        assert key_exists(data, "nodot") is False

    def test_key_with_brace(self):
        data = make_coordinator_data()
        assert key_exists(data, "parameters.{something}") is False

    def test_unknown_group(self):
        data = make_coordinator_data()
        assert key_exists(data, "unknown_group.some_key") is False

    def test_key_exists_exception_returns_false(self):
        """When the underlying data object raises, key_exists catches and returns False."""
        data = MagicMock()
        data.parameters.parameters.items.side_effect = RuntimeError("boom")
        assert key_exists(data, "parameters.some_key") is False


@pytest.fixture
def tiny_upstream_range(monkeypatch):
    """Pretend upstream defines only index 0, so indices 1+ are 'override-added'.

    FakeSensorGroup indexes items by insertion order, so without this every test
    index would sit inside the real upstream range (0..1125) and never be
    eligible for the absence rule.
    """
    monkeypatch.setattr(
        "custom_components.luxtronik2.common.UPSTREAM_MAX_DEFINED_INDEX",
        {"parameters": 0, "calculations": 0, "visibilities": 0},
    )


class TestRegisterPresence:
    def test_absent_register_returns_false(self, tiny_upstream_range):
        """A definition exists, but the controller returned a shorter block."""
        data = make_coordinator_data(
            parameters={"upstream_a": 1, "added_b": 2, "added_c": None},
            parameters_parsed_count=2,
        )
        assert key_exists(data, "parameters.upstream_a") is True  # index 0
        assert key_exists(data, "parameters.added_b") is True  # index 1 < 2
        assert key_exists(data, "parameters.added_c") is False  # index 2 >= 2

    def test_present_register_reading_none_is_still_present(self, tiny_upstream_range):
        """A SelectionBase register with an unknown code reads None but exists."""
        data = make_coordinator_data(
            parameters={"upstream_a": 1, "unknown_code": None},
            parameters_parsed_count=2,
        )
        assert key_exists(data, "parameters.unknown_code") is True

    def test_upstream_range_is_never_suppressed(self):
        """Even a wildly short block cannot hide a register upstream defines.

        This is what keeps 1.x controllers, which may return fewer values than
        anything in the diagnostics corpus, on the pre-change behaviour.
        """
        data = make_coordinator_data(
            parameters={"a": 1, "b": 2, "c": 3},
            parameters_parsed_count=0,
        )
        assert key_exists(data, "parameters.c") is True

    def test_upstream_max_index_itself_is_inside_the_range(self, monkeypatch):
        """The confinement is ``index <= upstream_max``, not ``<``.

        The highest index upstream defines is upstream's own, so it must stay on
        the pre-change behaviour even when the block stops right before it. This
        is the only case that separates the two operators: everywhere else an
        index at the boundary also satisfies ``index < parsed_count``.
        """
        monkeypatch.setattr(
            "custom_components.luxtronik2.common.UPSTREAM_MAX_DEFINED_INDEX",
            {"parameters": 1, "calculations": 1, "visibilities": 1},
        )
        data = make_coordinator_data(
            parameters={"upstream_a": 1, "upstream_b": 2},
            parameters_parsed_count=1,
        )
        assert key_exists(data, "parameters.upstream_b") is True  # index 1 == max

    def test_without_recorded_count_falls_back_to_definition(self, tiny_upstream_range):
        """Objects built without a parse() (tests, diagnostics) keep old behaviour."""
        data = make_coordinator_data(parameters={"a": 1, "b": 2})
        assert key_exists(data, "parameters.b") is True

    def test_rule_is_generic_across_groups(self, tiny_upstream_range):
        """The check is not parameters-only, even though only parameters can
        currently trigger it (lux_overrides adds nothing above the calculations
        or visibilities range)."""
        data = make_coordinator_data(
            calculations={"upstream_a": 1, "added_b": 2},
            calculations_parsed_count=1,
        )
        assert key_exists(data, "calculations.upstream_a") is True
        assert key_exists(data, "calculations.added_b") is False


class TestRegisterBeyondBlock:
    """Positive evidence only: the registry cleanup deletes on a True (#880)."""

    def test_register_past_the_block_is_beyond(self, tiny_upstream_range):
        data = make_coordinator_data(
            parameters={"upstream_a": 1, "added_b": 2, "added_c": None},
            parameters_parsed_count=2,
        )
        assert register_beyond_block(data, "parameters.added_c") is True
        assert register_beyond_block(data, "parameters.added_b") is False

    def test_upstream_range_is_never_beyond(self):
        data = make_coordinator_data(
            parameters={"a": 1, "b": 2}, parameters_parsed_count=0
        )
        assert register_beyond_block(data, "parameters.b") is False

    def test_without_recorded_count_nothing_is_beyond(self, tiny_upstream_range):
        data = make_coordinator_data(parameters={"a": 1, "b": 2})
        assert register_beyond_block(data, "parameters.b") is False

    def test_unknown_or_malformed_key_is_not_beyond(self, tiny_upstream_range):
        data = make_coordinator_data(parameters={"a": 1}, parameters_parsed_count=0)
        assert register_beyond_block(data, "parameters.not_defined") is False
        assert register_beyond_block(data, LC.UNSET) is False
        assert register_beyond_block(data, "no_group") is False
        assert register_beyond_block(data, "other.a") is False

    def test_lookup_error_is_not_beyond(self):
        data = MagicMock()
        type(data).parameters = property(
            lambda _self: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        assert register_beyond_block(data, "parameters.a") is False


# ===========================================================================
# read_smart_grid_inputs
# ===========================================================================


def _sg_data(evu_in=True, hzio_evu2=0, rfv=0.0, rfv_type=0, smart_grid="plus_minus"):
    return make_coordinator_data(
        calculations={
            "ID_WEB_EVUin": evu_in,
            "ID_WEB_HZIO_EVU2": hzio_evu2,
            "ID_WEB_Temperatur_RFV": rfv,
        },
        parameters={
            "ID_Einst_RFVEinb_akt": rfv_type,
            "ID_Einst_SmartGrid": smart_grid,
        },
    )


class TestReadSmartGridInputs:
    """SG1/SG2 land on different terminals per controller generation (#669)."""

    def test_hzio_wiring_reads_the_registers_verbatim(self):
        """The 2.1 / HMD2 case: EVU2 from calc 185, EVU1 from calc 31."""
        assert read_smart_grid_inputs(_sg_data(evu_in=True, hzio_evu2=1)) == (
            True,
            True,
        )
        assert read_smart_grid_inputs(_sg_data(evu_in=False, hzio_evu2=1)) == (
            False,
            True,
        )
        assert read_smart_grid_inputs(_sg_data(evu_in=True, hzio_evu2=0)) == (
            True,
            False,
        )
        assert read_smart_grid_inputs(_sg_data(evu_in=False, hzio_evu2=0)) == (
            False,
            False,
        )

    def test_rfv_wiring_reads_evu2_from_the_rfv_sign(self):
        """Luxtronik 2.0: SG2 sits on the room station terminal.

        Every row is one of the three-point SG sweep posted on 2026-08-20 in
        #669, together with the state the controller display showed for it.
        That set is the one that varies SG1, so it is the one that pins both
        inputs down.
        """
        # SG2 closed -> display state 3 -> EVU1=0, EVU2=1
        assert read_smart_grid_inputs(_sg_data(evu_in=False, rfv=-5.0)) == (False, True)
        # SG2 open -> display state 2 -> EVU1=0, EVU2=0
        assert read_smart_grid_inputs(_sg_data(evu_in=False, rfv=5.0)) == (False, False)
        # SG1 closed -> display state 1 -> EVU1=1, EVU2=0
        assert read_smart_grid_inputs(_sg_data(evu_in=True, rfv=5.0)) == (True, False)

    def test_rfv_wiring_passes_evu1_through(self):
        """EVU1 comes off calc 31 unchanged, exactly as on the other wirings.

        Releases 2026.08.17-2026.08.23 inverted it here. That is refuted by
        C0080, the controller's own operating state, which reads `evu` in
        exactly the dumps where calc 31 is True - so True is the EVU1=1 row.

        This asserts the pass-through only. The input pair here is EVU1=1 +
        EVU2=1, whose mapping to `increased` no dump confirms; see the caveat
        in read_smart_grid_inputs.
        """
        assert read_smart_grid_inputs(_sg_data(evu_in=True, rfv=-5.0)) == (True, True)
        assert read_smart_grid_inputs(_sg_data(evu_in=False, rfv=-5.0)) == (False, True)

    def test_room_station_configured_keeps_hzio(self):
        """A real room station owns the terminal, so it can never be SG2.

        Every unit in the diagnostics corpus with a station reads -2.0..0.0.
        """
        assert read_smart_grid_inputs(
            _sg_data(evu_in=True, hzio_evu2=1, rfv=-2.0, rfv_type=4)
        ) == (True, True)

    def test_idle_rfv_input_keeps_hzio(self):
        """The common case: no station, nothing wired, RFV reads exactly 0.0."""
        assert read_smart_grid_inputs(
            _sg_data(evu_in=True, hzio_evu2=1, rfv=0.0, rfv_type=0)
        ) == (True, True)

    def test_missing_registers_fall_back_to_hzio(self):
        """Firmware without RFV registers must keep the pre-#669 behaviour."""
        data = make_coordinator_data(
            calculations={"ID_WEB_EVUin": True, "ID_WEB_HZIO_EVU2": 1},
            parameters={"ID_Einst_SmartGrid": 1},
        )
        assert read_smart_grid_inputs(data) == (True, True)

    def test_smart_grid_off_keeps_hzio(self):
        """With SG disabled the terminal is not an SG contact by definition.

        Without this the heuristic would run on every install in the fleet,
        including the majority that never enabled SmartGrid.
        """
        assert read_smart_grid_inputs(
            _sg_data(evu_in=True, hzio_evu2=1, rfv=-5.0, smart_grid=0)
        ) == (True, True)

    def test_smart_grid_mode_value_is_enabled(self):
        """P1030 holds a mode, not a flag - the #669 unit reports 3, not 1.

        The tell that the mode counted as enabled is EVU2 coming off the RFV
        sign rather than the HZIO register, which reads 0 here.
        """
        assert read_smart_grid_inputs(
            _sg_data(evu_in=True, rfv=-5.0, smart_grid=3)
        ) == (True, True)

    def test_implausible_rfv_reading_keeps_hzio(self):
        """A signed Celsius register can report garbage; only the rails count.

        Without a ceiling such a reading would move a 2.1 unit onto the 2.0
        branch and read its SG2 off a temperature.
        """
        for rfv in (3276.7, -100.0):
            assert read_smart_grid_inputs(
                _sg_data(evu_in=True, hzio_evu2=1, rfv=rfv)
            ) == (True, True)

    def test_unreadable_room_station_setting_keeps_hzio(self):
        """P33 is an Unknown-datatype register, so do not trust its type."""
        for rfv_type in (None, "unknown"):
            assert read_smart_grid_inputs(
                _sg_data(evu_in=True, hzio_evu2=1, rfv=-5.0, rfv_type=rfv_type)
            ) == (True, True)

    def test_manual_evu2_replaces_hzio(self):
        """On a unit whose SG2 contact no register reports, the user says (#500).

        The manual value replaces calc 185 outright, in both directions - the
        register reads 0 forever there, so it has nothing to contribute.
        """
        data = _sg_data(evu_in=False, hzio_evu2=0)
        data.evu2_manual = True
        assert read_smart_grid_inputs(data) == (False, True)

        data = _sg_data(evu_in=False, hzio_evu2=1)
        data.evu2_manual = False
        assert read_smart_grid_inputs(data) == (False, False)

    def test_rfv_wiring_beats_manual_evu2(self):
        """A reading the controller reports outranks one the user typed in."""
        data = _sg_data(evu_in=False, rfv=-5.0)
        data.evu2_manual = False
        assert read_smart_grid_inputs(data) == (False, True)

    def test_no_manual_evu2_keeps_hzio(self):
        """None is "this unit has no manual input" - every unit but the listed models."""
        data = _sg_data(evu_in=True, hzio_evu2=1)
        assert data.evu2_manual is None
        assert read_smart_grid_inputs(data) == (True, True)


class TestEvu2ManualInputRequired:
    """Which units get a manual EVU2 input instead of calc 185 (#500)."""

    def _data(self, model, smart_grid="plus_minus"):
        return make_coordinator_data(
            parameters={"ID_Einst_SmartGrid": smart_grid},
            calculations={"ID_WEB_Code_WP_akt": model},
        )

    @pytest.mark.parametrize("model", ["MSW2-9S"])
    @pytest.mark.parametrize("smart_grid", ["plus_minus", "sg_1_0", "sg_1_1"])
    def test_listed_model_with_smart_grid_on(self, model, smart_grid):
        assert evu2_manual_input_required(self._data(model, smart_grid)) is True

    @pytest.mark.parametrize("smart_grid", ["off", 0, None])
    def test_listed_model_with_smart_grid_off(self, smart_grid):
        """With SG off nothing reads SG2, so there is nothing to supply."""
        assert evu2_manual_input_required(self._data("MSW2-9S", smart_grid)) is False

    @pytest.mark.parametrize("model", ["MSW2-6S", "MSW4-16", "WZS", "", None])
    def test_other_models(self, model):
        assert evu2_manual_input_required(self._data(model)) is False

    def test_missing_model_register(self):
        assert evu2_manual_input_required(make_coordinator_data()) is False


# ===========================================================================
# get_sensor_data
# ===========================================================================


class TestGetSensorData:
    def test_none_coordinator(self):
        assert get_sensor_data(None, "parameters.some_key") is None

    def test_unset_key(self):
        data = make_coordinator_data()
        assert get_sensor_data(data, LC.UNSET) is None

    def test_none_key(self):
        data = make_coordinator_data()
        assert get_sensor_data(data, None) is None

    def test_key_without_dot(self):
        data = make_coordinator_data()
        assert get_sensor_data(data, "nodot", warn_unset=False) is None

    def test_key_with_brace(self):
        data = make_coordinator_data()
        assert get_sensor_data(data, "parameters.{template}") is None

    def test_get_parameter_value(self):
        data = make_coordinator_data(parameters={"ID_Ba_Hz_akt": "Automatic"})
        assert get_sensor_data(data, "parameters.ID_Ba_Hz_akt") == "Automatic"

    def test_get_calculation_value_boolean(self):
        data = make_coordinator_data(calculations={"ID_WEB_SH_BWW": True})
        assert get_sensor_data(data, "calculations.ID_WEB_SH_BWW") is True

    def test_get_calculation_value(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TVL": 30.0})
        assert get_sensor_data(data, "calculations.ID_WEB_Temperatur_TVL") == 30.0

    def test_get_visibility_value(self):
        data = make_coordinator_data(visibilities={"ID_Visi_Solar": 0})
        assert get_sensor_data(data, "visibilities.ID_Visi_Solar") == 0

    def test_unknown_group_raises(self):
        data = make_coordinator_data()
        with pytest.raises(NotImplementedError):
            get_sensor_data(data, "unknown_group.some_key")

    def test_missing_sensor_returns_none(self):
        data = make_coordinator_data()
        assert get_sensor_data(data, "parameters.nonexistent") is None

    def test_raw_value_skips_correction(self):
        # C0080_STATUS would normally be corrected, but raw_value=True skips it
        data = make_coordinator_data(calculations={"ID_WEB_WP_BZ_akt": "heating"})
        result = get_sensor_data(data, LC.C0080_STATUS, raw_value=True)
        assert result == "heating"


# ===========================================================================
# normalize_sensor_value
# ===========================================================================


class TestNormalizeSensorValue:
    def test_none_value_passthrough(self):
        assert (
            normalize_sensor_value(None, make_coordinator_data(), LC.C0080_STATUS)
            is None
        )

    def test_none_coordinator_passthrough(self):
        assert normalize_sensor_value("heating", None, LC.C0080_STATUS) == "heating"

    def test_none_sensor_id_passthrough(self):
        assert (
            normalize_sensor_value("heating", make_coordinator_data(), None)
            == "heating"
        )

    def test_unrelated_sensor_passthrough(self):
        data = make_coordinator_data()
        assert normalize_sensor_value(42.0, data, "parameters.ID_Ba_Hz_akt") == 42.0

    def test_status_spaces_replaced(self):
        data = make_coordinator_data()
        result = normalize_sensor_value("some value", data, LC.C0080_STATUS)
        assert " " not in result
        assert result == "some_value"

    def test_status_slashes_replaced(self):
        data = make_coordinator_data()
        result = normalize_sensor_value("a/b", data, LC.C0117_STATUS_LINE_1)
        assert "/" not in result
        assert result == "a_b"

    def test_status_line_lowered(self):
        data = make_coordinator_data()
        result = normalize_sensor_value("HEATING", data, LC.C0119_STATUS_LINE_3)
        assert result == "heating"

    def test_error_reason_minus1_int(self):
        data = make_coordinator_data()
        result = normalize_sensor_value(-1, data, LC.C0100_ERROR_REASON)
        assert result == "minus_1"

    def test_error_reason_minus1_str(self):
        data = make_coordinator_data()
        result = normalize_sensor_value("-1", data, LC.C0100_ERROR_REASON)
        assert result == "minus_1"

    def test_error_reason_normal(self):
        data = make_coordinator_data()
        result = normalize_sensor_value(5, data, LC.C0100_ERROR_REASON)
        assert result == 5

    def test_status_line1_heatpump_coming_workaround(self):
        """If heatpump_coming but timer_scb_on < 10 and timer_scb_off > 0, returns heatpump_shutdown."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_Time_SSPEIN_akt": 5,
                "ID_WEB_Time_SSPAUS_akt": 100,
            }
        )
        result = normalize_sensor_value(
            LuxStatus1Option.heatpump_coming, data, LC.C0117_STATUS_LINE_1
        )
        assert result == LuxStatus1Option.heatpump_shutdown

    def test_status_no_request_passive_cooling(self):
        """If no_request + status_line3 shows cooling → returns cooling."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.cooling,
            }
        )
        result = normalize_sensor_value(
            LuxOperationMode.no_request, data, LC.C0080_STATUS
        )
        assert result == LuxOperationMode.cooling

    def _line3_heating(self, counter_running: bool, **calculations):
        """no_request + status line 3 heating: the state passive cooling hides in."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.heating,
                **calculations,
            }
        )
        data.cooling_counter_running = counter_running
        return normalize_sensor_value(
            LuxOperationMode.no_request, data, LC.C0080_STATUS
        )

    def test_running_cooling_counter_reports_cooling(self):
        """The controller reports passive cooling as no_request + heating (#404).

        Its own cooling counter (C0066) is what tells that state apart from an
        idle heat pump.
        """
        result = self._line3_heating(counter_running=True)
        assert result == LuxOperationMode.cooling

    def test_cooling_temperatures_without_counter_stay_no_request(self):
        """Temperatures that look like cooling no longer report cooling (#826).

        On an idle MSW2-9S the return read 0.1 K above the flow and the brine
        outlet sat 1 K above the inlet with the brine flow showing 400 l/h, so
        the old temperature heuristic flipped the status to cooling every
        minute or two while the cooling counter never moved.
        """
        result = self._line3_heating(
            counter_running=False,
            ID_WEB_Temperatur_TVL=29.1,
            ID_WEB_Temperatur_TRL=29.2,
            ID_WEB_Temperatur_TWE=16.5,
            ID_WEB_Temperatur_TWA=17.5,
            ID_WEB_Durchfluss_WQ=400.0,
            ID_WEB_VBOout=False,
        )
        assert result == LuxOperationMode.no_request

    def test_running_counter_reports_cooling_whatever_the_temperatures(self):
        """A flow-meter dropout or a 0.1 K tick must not clear real cooling.

        Issue #773: the flow register dropped to 0 for one poll on ~20% of
        polls through every cooling cycle. With the counter deciding, none of
        the temperature or circulation readings can veto cooling.
        """
        result = self._line3_heating(
            counter_running=True,
            ID_WEB_Temperatur_TVL=25.0,
            ID_WEB_Temperatur_TRL=20.0,
            ID_WEB_Temperatur_TWE=15.0,
            ID_WEB_Temperatur_TWA=10.0,
            ID_WEB_Durchfluss_WQ=0.0,
            ID_WEB_VBOout=False,
        )
        assert result == LuxOperationMode.cooling

    def test_status_line3_thermal_desinfection_maps_to_domestic_water(self):
        """If status_line3 is thermal disinfection, C0080_STATUS becomes
        domestic_water. The register holds the library's spelling, with a space;
        the check once compared that to the underscore option and never fired."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": "thermal desinfection",
            }
        )
        result = normalize_sensor_value(LuxOperationMode.heating, data, LC.C0080_STATUS)
        assert result == LuxOperationMode.domestic_water

    @pytest.mark.parametrize(
        ("heater", "expected"),
        [
            (False, LuxOperationMode.no_request),
            # Was renamed compressor_heater by a workaround the library's
            # mislabel needed; that name never matched the idle check.
            (True, LuxOperationMode.domestic_water),
        ],
    )
    def test_compressor_heating_up_with_no_request_line3(self, heater, expected):
        """Line 1 code 7 (compressor heating up, which the library called pump
        forerun) counts as idle only while the compressor heater is off."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile1": LuxStatus1Option.compressor_heating_up,
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_ZUPout": False,
                "ID_WEB_LIN_VDH_out": heater,
            }
        )
        result = normalize_sensor_value(
            LuxOperationMode.domestic_water, data, LC.C0080_STATUS
        )
        assert result == expected

    @pytest.mark.parametrize(
        "line3",
        [
            LuxStatus3Option.fault,
            LuxStatus3Option.compressor_heater,
            LuxStatus3Option.domestic_water_post_heating,
            LuxStatus3Option.pressure_compensation,
        ],
    )
    def test_line3_codes_the_library_lacked_still_count_as_idle(self, line3):
        """Line 3 codes 15 and 18-20 decoded to None before the firmware table
        named them, and None counts as idle; naming them changes nothing."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile1": LuxStatus1Option.heatpump_idle,
                "ID_WEB_HauptMenuStatus_Zeile3": line3,
                "ID_WEB_ZUPout": False,
            }
        )
        result = normalize_sensor_value(LuxOperationMode.heating, data, LC.C0080_STATUS)
        assert result == LuxOperationMode.no_request

    def test_thermal_desinfection_on_second_heat_source_maps_to_domestic_water(self):
        """If line3 is no_request/cycle_lock with AddHeat and recirculation, return domestic_water."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_BUPout": True,
                "ID_WEB_ZW1out": True,
            }
        )
        result = normalize_sensor_value(
            LuxOperationMode.no_request, data, LC.C0080_STATUS
        )
        assert result == LuxOperationMode.domestic_water

    def test_heating_without_compressor_and_additional_heat(self):
        """If heating mode but compressor & additional heat generator off → no_request."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_VD1out": False,  # C0044_COMPRESSOR -> False
                "ID_WEB_VD2out": False,  # C0045_COMPRESSOR2 -> False
                "ID_WEB_ZW1out": False,  # C0048_ADDITIONAL_HEAT_GENERATOR -> False
            }
        )
        result = normalize_sensor_value(LuxOperationMode.heating, data, LC.C0080_STATUS)
        assert result == LuxOperationMode.no_request

    def test_heating_on_compressor_2_alone_stays_heating(self):
        """A twin unit heating on compressor 2 alone is heating, not idle (#836).

        The controller alternates its two compressors, so VD1 off with VD2 on
        is a routine heating run on a twin, not a stopped heat pump.
        """
        data = make_coordinator_data(
            calculations={
                "ID_WEB_VD1out": False,
                "ID_WEB_VD2out": True,
                "ID_WEB_ZW1out": False,
            }
        )
        result = normalize_sensor_value(LuxOperationMode.heating, data, LC.C0080_STATUS)
        assert result == LuxOperationMode.heating

    def test_dhw_hold_converts_no_request_to_domestic_water(self):
        """During the DHW->TDI transition the status must stay domestic_water."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_BUPout": True,
                "ID_WEB_ZW1out": False,
            }
        )
        data.dhw_transition_hold = True
        result = normalize_sensor_value(
            LuxOperationMode.no_request, data, LC.C0080_STATUS
        )
        assert result == LuxOperationMode.domestic_water

    def test_no_dhw_hold_leaves_no_request_alone(self):
        """Without an active hold the existing no_request behaviour is unchanged."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_BUPout": True,
                "ID_WEB_ZW1out": False,
            }
        )
        result = normalize_sensor_value(
            LuxOperationMode.no_request, data, LC.C0080_STATUS
        )
        assert result == LuxOperationMode.no_request

    def test_dhw_hold_does_not_mask_cooling(self):
        """A hold must never override a mode the heat pump genuinely moved into."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.cooling,
            }
        )
        data.dhw_transition_hold = True
        result = normalize_sensor_value(
            LuxOperationMode.no_request, data, LC.C0080_STATUS
        )
        assert result == LuxOperationMode.cooling

    def test_dhw_hold_does_not_affect_other_sensors(self):
        """The hold is scoped to C0080_STATUS only."""
        data = make_coordinator_data(
            calculations={"ID_WEB_HauptMenuStatus_Zeile1": "Heatpump Idle"}
        )
        data.dhw_transition_hold = True
        result = normalize_sensor_value("Heatpump Idle", data, LC.C0117_STATUS_LINE_1)
        assert result == LuxStatus1Option.heatpump_idle


# ===========================================================================
# state_as_number_or_none
# ===========================================================================


class TestStateAsNumberOrNone:
    def test_none_state(self):
        assert state_as_number_or_none(None) is None

    def test_none_state_with_default(self):
        assert state_as_number_or_none(None, default=42.0) == 42.0

    def test_unavailable_state(self):
        state = MagicMock()
        state.state = "unavailable"
        assert state_as_number_or_none(state) is None

    def test_unavailable_state_with_default(self):
        state = MagicMock()
        state.state = "unavailable"
        assert state_as_number_or_none(state, default=10.0) == 10.0

    def test_numeric_state(self):
        state = MagicMock()
        state.state = "42.5"
        result = state_as_number_or_none(state)
        assert result == 42.5

    def test_non_numeric_garbage_state(self):
        state = MagicMock()
        state.state = "N/A"
        assert state_as_number_or_none(state) is None

    def test_non_numeric_garbage_state_with_default(self):
        state = MagicMock()
        state.state = "N/A"
        assert state_as_number_or_none(state, default=10.0) == 10.0


# ===========================================================================
# normalize_write_value
# ===========================================================================


class TestNormalizeWriteValue:
    def test_int_string(self):
        assert normalize_write_value("42") == 42

    def test_negative_int_string(self):
        assert normalize_write_value("-5") == -5

    def test_non_numeric_string(self):
        assert normalize_write_value("hello") == "hello"

    def test_float_string_becomes_float(self):
        # The text selector sends "22.5"; left a string, the write's
        # read-back (22.5) never matched it and confirmation failed (#811).
        assert normalize_write_value("22.5") == 22.5

    def test_fractional_float_is_not_truncated(self):
        # int(-1.5) == -1 wrote -1.0 K to a 0.5 K-step register (#811).
        result = normalize_write_value(-1.5)
        assert result == -1.5
        assert isinstance(result, float)

    def test_integral_float_becomes_int(self):
        # Identity datatypes (Unknown, Seconds, ...) queue the value as-is and
        # Luxtronik.write() skips anything that is not an int.
        result = normalize_write_value(22.0)
        assert result == 22
        assert isinstance(result, int)

    def test_integral_float_string_becomes_int(self):
        result = normalize_write_value("22.0")
        assert result == 22
        assert isinstance(result, int)

    def test_int_passes_through(self):
        result = normalize_write_value(3)
        assert result == 3
        assert isinstance(result, int)

    def test_bool_passes_through(self):
        assert normalize_write_value(True) is True

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
    def test_non_finite_string_is_left_alone(self, value):
        # Passing a non-finite float on crashes the datatype's int() conversion.
        assert normalize_write_value(value) == value

    def test_empty_string(self):
        assert normalize_write_value("") == ""


# ===========================================================================
# async_get_mac_address
# ===========================================================================


class TestAsyncGetMacAddress:
    @pytest.mark.asyncio
    async def test_ipv4_address(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(return_value="aa:bb:cc:dd:ee:ff")
        result = await async_get_mac_address(hass, "192.168.1.100")
        assert result == "aa:bb:cc:dd:ee:ff"

    @pytest.mark.asyncio
    async def test_ipv6_address(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(return_value="aa:bb:cc:dd:ee:ff")
        result = await async_get_mac_address(hass, "::1")
        assert result == "aa:bb:cc:dd:ee:ff"

    @pytest.mark.asyncio
    async def test_hostname(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(return_value="aa:bb:cc:dd:ee:ff")
        result = await async_get_mac_address(hass, "heatpump.local")
        assert result == "aa:bb:cc:dd:ee:ff"

    @pytest.mark.asyncio
    async def test_no_mac_returns_none(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(return_value=None)
        result = await async_get_mac_address(hass, "192.168.1.100")
        assert result is None

    @pytest.mark.asyncio
    async def test_empty_mac_returns_none(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(return_value="")
        result = await async_get_mac_address(hass, "192.168.1.100")
        assert result is None


# ===========================================================================
# smart_grid_mode / smart_grid_status
# ===========================================================================


class TestSmartGridMode:
    """P1030 holds a 4-option mode, not a flag (Lux 2.0 manual 83055300k p29).

    The SmartGridMode datatype decodes the register to the menu entry's name,
    so that is what the helper normally sees; raw codes are still accepted for
    data that never went through the datatype.
    """

    def test_off_reads_as_off(self):
        assert smart_grid_mode(_sg_data(smart_grid="off")) == "off"

    def test_plus_minus(self):
        assert smart_grid_mode(_sg_data(smart_grid="plus_minus")) == "plus_minus"

    def test_sg_1_0(self):
        assert smart_grid_mode(_sg_data(smart_grid="sg_1_0")) == "sg_1_0"

    def test_sg_1_1(self):
        """The Luxtronik 2.0 unit in #669 runs this one."""
        assert smart_grid_mode(_sg_data(smart_grid="sg_1_1")) == "sg_1_1"

    def test_an_undecoded_raw_code_is_decoded_here(self):
        assert smart_grid_mode(_sg_data(smart_grid=3)) == "sg_1_1"
        assert smart_grid_mode(_sg_data(smart_grid=0)) == "off"

    def test_boolean_true_reads_as_plus_minus(self):
        """Firmware reporting the register as a flag means the classic table."""
        assert smart_grid_mode(_sg_data(smart_grid=True)) == "plus_minus"

    def test_an_undocumented_mode_falls_back_to_plus_minus(self):
        """The datatype passes an unknown code through rather than nulling it,
        so a fifth mode still leaves SmartGrid switched on."""
        assert smart_grid_mode(_sg_data(smart_grid=4)) == "plus_minus"
        assert smart_grid_mode(_sg_data(smart_grid="Ja")) == "plus_minus"

    def test_missing_register_is_off(self):
        data = make_coordinator_data(calculations={"ID_WEB_EVUin": True})
        assert smart_grid_mode(data) == "off"


class TestSmartGridStatus:
    """Each mode has its own state table (83055300k p32-33)."""

    @pytest.mark.parametrize(
        ("evu1", "evu2", "expected"),
        [
            (True, False, LuxSmartGridStatus.locked),
            (False, False, LuxSmartGridStatus.reduced),
            (False, True, LuxSmartGridStatus.normal),
            (True, True, LuxSmartGridStatus.increased),
        ],
    )
    def test_plus_minus_table(self, evu1, evu2, expected):
        """Mode 1 is what the integration shipped before, unchanged."""
        assert smart_grid_status("plus_minus", evu1, evu2) == expected

    @pytest.mark.parametrize(
        ("evu1", "evu2", "expected"),
        [
            (True, False, LuxSmartGridStatus.locked),
            (False, False, LuxSmartGridStatus.normal),
            (False, True, LuxSmartGridStatus.increased),
            (True, True, LuxSmartGridStatus.start_command),
        ],
    )
    def test_sg_1_0_table(self, evu1, evu2, expected):
        assert smart_grid_status("sg_1_0", evu1, evu2) == expected

    @pytest.mark.parametrize(
        ("evu1", "evu2", "expected"),
        [
            (True, False, LuxSmartGridStatus.power_limitation),
            (False, False, LuxSmartGridStatus.normal),
            (False, True, LuxSmartGridStatus.increased),
            (True, True, LuxSmartGridStatus.power_limitation),
        ],
    )
    def test_sg_1_1_table(self, evu1, evu2, expected):
        """Both contacts closed is power limitation, not increased operation -
        which is why the #669 unit went straight into the EVU lockout there."""
        assert smart_grid_status("sg_1_1", evu1, evu2) == expected

    def test_unknown_mode_uses_the_plus_minus_table(self):
        assert smart_grid_status("sg_2_0", True, True) == LuxSmartGridStatus.increased


def test_every_selectable_mode_has_a_state_table():
    """The mode numbers live in two modules; a drift would leave a mode the
    user can select but the status sensor silently reads as "+/-"."""
    from custom_components.luxtronik2.common import SMART_GRID_STATE_TABLES
    from custom_components.luxtronik2.const import SMART_GRID_MODE_CODES

    selectable = {v for v in SMART_GRID_MODE_CODES.values() if v != "off"}
    assert selectable == set(SMART_GRID_STATE_TABLES)


class TestSmartGridModeOffForms:
    """Every shape a controller can report for "SmartGrid off"."""

    @pytest.mark.parametrize("value", ["off", 0, "0", False, "", "false", "False"])
    def test_reads_as_off(self, value):
        assert smart_grid_mode(_sg_data(smart_grid=value)) == "off"
        assert smart_grid_enabled(_sg_data(smart_grid=value)) is False
