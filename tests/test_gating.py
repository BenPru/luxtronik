"""Tests for gating: whether an entity or device exists on this heat pump."""

from __future__ import annotations

from itertools import product
from typing import Any
from unittest.mock import MagicMock, patch

from luxtronik.datatypes import HeatpumpCode
from packaging.version import Version
import pytest

from conftest import make_coordinator, make_coordinator_data
from custom_components.luxtronik2 import gating

# ===========================================================================
# Helpers
# ===========================================================================
from custom_components.luxtronik2.base import active_descriptions
from custom_components.luxtronik2.binary_sensor_entities_predefined import (
    BINARY_SENSORS,
)
from custom_components.luxtronik2.const import (
    AIR_INVERTER_MODELS,
    CONF_DISABLED_ENTITY_GROUPS,
    HPGEN2_BRINE_MODELS,
    HPGEN2_MODELS,
    HZIO_INVERTER_MODELS,
    MSW_INVERTER_MODELS,
    NON_REVERSING_BRINE_MODELS,
    OTHER_AIR_INVERTER_MODELS,
    DeviceKey,
    EntityGroup,
    LuxCalculation as LC,
    LuxMkTypes,
    LuxParameter as LP,
    SensorKey,
)
from custom_components.luxtronik2.coordinator import (
    LuxtronikCoordinator,
)
from custom_components.luxtronik2.gating import evaluate_formula
from custom_components.luxtronik2.lux_overrides import (
    update_Luxtronik_HeatpumpCodes,
)
from custom_components.luxtronik2.model import (
    LuxtronikEntityDescription,
    LuxtronikSensorDescription,
)
from custom_components.luxtronik2.number_entities_predefined import NUMBER_SENSORS
from custom_components.luxtronik2.select_entities_predefined import SELECT_ENTITIES
from custom_components.luxtronik2.sensor_entities_predefined import SENSORS
from custom_components.luxtronik2.switch_entities_predefined import SWITCHES

# ===========================================================================
# device_key_active
# ===========================================================================


class TestDeviceKeyActive:
    def test_heatpump_always_active(self):
        coord = make_coordinator()
        assert gating.device_key_active(coord, DeviceKey.heatpump) is True

    def test_energy_management_always_active(self):
        """Each entity on it keeps its own gate; the device adds none."""
        coord = make_coordinator()
        assert gating.device_key_active(coord, DeviceKey.energy_management) is True

    def test_heating_active(self):
        coord = make_coordinator(calculations={"ID_WEB_Zaehler_BetrZeitHz": 100})
        assert gating.device_key_active(coord, DeviceKey.heating) is True

    def test_heating_always_active_without_usage_hours(self):
        """Heating device should show up even if heating has never run yet (#655)."""
        coord = make_coordinator(calculations={"ID_WEB_Zaehler_BetrZeitHz": 0})
        assert gating.device_key_active(coord, DeviceKey.heating) is True

    def test_domestic_water_active(self):
        coord = make_coordinator(calculations={"ID_WEB_Zaehler_BetrZeitBW": 100})
        assert gating.device_key_active(coord, DeviceKey.domestic_water) is True

    def test_domestic_water_inactive(self):
        coord = make_coordinator(calculations={"ID_WEB_Zaehler_BetrZeitBW": 0})
        assert gating.device_key_active(coord, DeviceKey.domestic_water) is False

    def test_domestic_water_active_on_a_fresh_install(self):
        """A freshly commissioned pump has a DHW sensor but no DHW hours yet.

        #820's reporter saw no hot water entities until the first DHW run;
        9ZW215 in the diagnostics corpus reads 17.7 C with 23 s of DHW hours.
        """
        coord = make_coordinator(
            calculations={
                "ID_WEB_Zaehler_BetrZeitBW": 0,
                "ID_WEB_Temperatur_TBW": 17.7,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.domestic_water) is True

    def test_domestic_water_hours_win_over_an_unwired_reading(self):
        coord = make_coordinator(
            calculations={
                "ID_WEB_Zaehler_BetrZeitBW": 100,
                "ID_WEB_Temperatur_TBW": 75.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.domestic_water) is True

    @pytest.mark.parametrize(
        "dhw_temp",
        [
            # The three heating-only units in the corpus (V3.90/V3.92) read
            # 75.0; 0.0 and 5.0 are the other unwired-sensor placeholders.
            75.0,
            0.0,
            5.0,
            # A controller that does not return the register at all.
            None,
        ],
    )
    def test_domestic_water_inactive_with_an_unwired_dhw_sensor(self, dhw_temp):
        coord = make_coordinator(
            calculations={
                "ID_WEB_Zaehler_BetrZeitBW": 0,
                "ID_WEB_Temperatur_TBW": dhw_temp,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.domestic_water) is False

    def test_cooling_active(self):
        coord = make_coordinator(calculations={"ID_WEB_Zaehler_BetrZeitKue": 100})
        assert gating.device_key_active(coord, DeviceKey.cooling) is True

    def test_cooling_inactive(self):
        coord = make_coordinator(calculations={"ID_WEB_Zaehler_BetrZeitKue": 0})
        assert gating.device_key_active(coord, DeviceKey.cooling) is False

    def test_cooling_active_without_usage_hours_when_configured(self):
        """Cooling device should show up even if cooling has never run yet (#655)."""
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitKue": 0},
            parameters={"ID_Einst_MK1Typ_akt": 3},  # LuxMkTypes.cooling.value
        )
        assert gating.device_key_active(coord, DeviceKey.cooling) is True

    def test_ventilation_active_when_both_air_temperatures_report(self):
        """A ventilation module reports real supply and exhaust air
        temperatures; units without one report 0.0 for both (issue #729)."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 17.4,
                "ID_WEB_Temp_Lueftung_Abluft": 21.2,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is True

    def test_ventilation_inactive_when_both_air_temperatures_are_zero(self):
        """The no-module signal: both channels flat at 0.0 (measured on an
        Alpha Innotec MSW4-16, which has no ventilation module)."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 0.0,
                "ID_WEB_Temp_Lueftung_Abluft": 0.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is False

    def test_ventilation_active_when_only_one_air_temperature_reports(self):
        """One live channel is enough. #729's reporter runs a working module
        whose exhaust channel has no sensor, so requiring both would hide the
        device from the installation that asked for it."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 0.0,
                "ID_WEB_Temp_Lueftung_Abluft": 21.2,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is True

    def test_ventilation_active_when_other_channel_is_a_sentinel(self):
        """5.0 is the unwired-sensor placeholder, not a reading: #729's
        exhaust channel held it for 18 h without a single state change while
        supply drifted through 229. The live supply channel decides."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 24.1,
                "ID_WEB_Temp_Lueftung_Abluft": 5.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is True

    def test_ventilation_inactive_when_both_channels_are_sentinels(self):
        """5.0 / 75.0 are the same placeholders unconnected TRL_ext, TEE and
        TFB1-3 channels report, so two of them are no evidence of a module."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 75.0,
                "ID_WEB_Temp_Lueftung_Abluft": 5.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is False

    def test_ventilation_inactive_when_air_temperatures_are_not_numeric(self):
        """A non-numeric reading is not evidence of a ventilation module, and
        must not raise out of a device-gating check either."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": "n/a",
                "ID_WEB_Temp_Lueftung_Abluft": "n/a",
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is False

    def test_ventilation_inactive_when_air_temperatures_missing(self):
        """Firmware that does not expose these calculations at all must not
        produce a ventilation device."""
        coord = make_coordinator(calculations={})
        assert gating.device_key_active(coord, DeviceKey.ventilation) is False

    def test_ventilation_stays_active_once_detected(self):
        """The detection latches on, because the evidence is a live reading.

        A supply-air channel genuinely passing through 0.0 or 5.0 C - while
        the exhaust channel sits on the unwired 5.0 sentinel - makes both
        channels look absent for that poll. Without the latch the device
        would disappear and come back, and `text.py` (the only per-poll
        caller of `entity_active`) would tear its schedule entities down and
        rebuild them each time.
        """
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 17.4,
                "ID_WEB_Temp_Lueftung_Abluft": 5.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is True

        # The supply air drifts down onto a sentinel: both channels now look
        # absent, but the module has not gone anywhere.
        coord.data = make_coordinator_data(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 5.0,
                "ID_WEB_Temp_Lueftung_Abluft": 5.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is True

    def test_ventilation_detected_on_a_later_poll(self):
        """A first poll landing on a sentinel must not be final.

        This is why the gate latches on rather than being evaluated once at
        setup: a restart during a cold spell would otherwise hide the module
        for the whole session.
        """
        coord = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 0.0,
                "ID_WEB_Temp_Lueftung_Abluft": 0.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is False

        coord.data = make_coordinator_data(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 17.4,
                "ID_WEB_Temp_Lueftung_Abluft": 0.0,
            }
        )
        assert gating.device_key_active(coord, DeviceKey.ventilation) is True

    def test_ventilation_latch_is_per_coordinator(self):
        """The latch lives in memory, so a fresh entry re-detects."""
        detected = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 17.4,
                "ID_WEB_Temp_Lueftung_Abluft": 21.2,
            }
        )
        assert gating.device_key_active(detected, DeviceKey.ventilation) is True

        fresh = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 0.0,
                "ID_WEB_Temp_Lueftung_Abluft": 0.0,
            }
        )
        assert gating.device_key_active(fresh, DeviceKey.ventilation) is False
        assert detected.ventilation_detected is True
        assert fresh.ventilation_detected is False

    def test_unknown_device_key_raises(self):
        coord = make_coordinator()
        with pytest.raises(NotImplementedError):
            gating.device_key_active(coord, "unknown_key")


class TestDetectionMethods:
    def test_detect_solar_not_present(self):
        coord = make_coordinator(
            visibilities={
                "ID_Visi_Solar": 0,
                "ID_Visi_Solar_Kollektor": 0,
                "ID_Visi_Solar_Puffer": 0,
            },
            parameters={"ID_BSTD_Solar": 0},
        )
        assert gating._detect_solar_present(coord) is False

    def test_v0250_alone_is_not_solar(self):
        """V0250 matched the solar hours on all 43 corpus units, so it adds
        nothing; a flag is no evidence on its own (corpus, 2026-12)."""
        coord = make_coordinator(
            visibilities={"ID_Visi_Solar": 1},
            parameters={"ID_BSTD_Solar": 0},
            calculations={"ID_WEB_Temperatur_TSS": 150.0},
        )
        assert gating.has_solar(coord) is False

    @pytest.mark.parametrize(("hours", "expected"), [(100.0, True), (0, False)])
    def test_has_solar_is_the_detection(self, hours, expected):
        coord = make_coordinator(parameters={"ID_BSTD_Solar": hours})
        assert gating.has_solar(coord) is expected

    @pytest.mark.parametrize(
        ("parameters", "expected"),
        [
            ({"ID_BSTD_Solar": 0}, True),
            ({"ID_BSTD_Solar": 100.0}, False),
            # Without the solar hours "no solar" is not established: the
            # detection's main evidence was never read.
            ({}, False),
        ],
    )
    def test_solar_ruled_out_needs_p0882_returned(self, parameters, expected):
        coord = make_coordinator(parameters=parameters)
        assert gating.solar_ruled_out(coord) is expected

    def test_detect_solar_by_operation_hours(self):
        coord = make_coordinator(
            parameters={"ID_BSTD_Solar": 100.0},
        )
        assert gating._detect_solar_present(coord) is True

    def test_detect_solar_ignores_collector_temp(self):
        # The only unit in the diagnostics corpus with solar reads 5.0 on its
        # collector sensor, and every unit with V0038 set reads 5.0 too, so
        # the collector reading carries no evidence either way (#820).
        coord = make_coordinator(
            visibilities={
                "ID_Visi_Solar": 0,
                "ID_Visi_Temp_Solarkoll": 1,
            },
            parameters={"ID_BSTD_Solar": 0},
            calculations={"ID_WEB_Temperatur_TSK": 25.0},
        )
        assert gating._detect_solar_present(coord) is False

    def test_detect_solar_by_buffer_temp(self):
        coord = make_coordinator(
            visibilities={"ID_Visi_Solar": 0},
            parameters={"ID_BSTD_Solar": 0},
            calculations={"ID_WEB_Temperatur_TSS": 50.0},
        )
        assert gating._detect_solar_present(coord) is True

    @pytest.mark.parametrize(
        "buffer_temp",
        [
            # An unwired buffer sensor reads 150.0 on 13 corpus units and 0.0
            # on 18 others - the 0.0 ones all detected phantom solar (#820).
            0.0,
            150.0,
            None,
        ],
    )
    def test_detect_solar_ignores_unwired_buffer_sensor(self, buffer_temp):
        coord = make_coordinator(
            visibilities={
                "ID_Visi_Solar": 0,
                "ID_Visi_Temp_Solarkoll": 1,
                "ID_Visi_Temp_Solarsp": 1,
            },
            parameters={"ID_BSTD_Solar": 0},
            calculations={
                "ID_WEB_Temperatur_TSK": 5.0,
                "ID_WEB_Temperatur_TSS": buffer_temp,
            },
        )
        assert gating._detect_solar_present(coord) is False

    def test_detect_solar_known_false_positive_buffer_mirrors_dhw(self):
        # Known false positive, kept on purpose: an LWC407 on V1.90.0
        # (210304_08d) copies its DHW sensor into TSS (40.8/40.8 and
        # 44.4/44.4 in two dumps) with no solar fitted. Treating a mirror as
        # "no solar" would also hide a real solar system whose buffer sensor
        # sits in the DHW tank and happens to read the same value.
        coord = make_coordinator(
            visibilities={"ID_Visi_Solar": 0},
            parameters={"ID_BSTD_Solar": 0},
            calculations={
                "ID_WEB_Temperatur_TSK": 0.0,
                "ID_WEB_Temperatur_TSS": 44.4,
                "ID_WEB_Temperatur_TBW": 44.4,
            },
        )
        assert gating._detect_solar_present(coord) is True

    def test_detect_dhw_circulation_pump_present(self):
        coord = make_coordinator(
            parameters={"ID_Einst_BWZIP_akt": 0},
        )
        assert gating._detect_dhw_circulation_pump_present(coord) is True

    def test_detect_dhw_circulation_pump_not_present(self):
        coord = make_coordinator(
            parameters={"ID_Einst_BWZIP_akt": 1},
        )
        assert gating._detect_dhw_circulation_pump_present(coord) is False

    def test_detect_dhw_circulation_pump_none(self):
        coord = make_coordinator()
        assert gating._detect_dhw_circulation_pump_present(coord) is False

    def test_detect_cooling_present(self):
        coord = make_coordinator(
            parameters={
                "ID_Einst_MK1Typ_akt": 3,  # LuxMkTypes.cooling.value
            },
        )
        assert gating.detect_cooling_present(coord) is True

    def test_detect_cooling_present_from_a_decoded_name(self):
        """Same register, bigger blast radius: this one gates has_cooling,
        so a silently False comparison removes the whole cooling device.
        """
        coord = make_coordinator(
            parameters={"ID_Einst_MK1Typ_akt": LuxMkTypes.heating_cooling.name},
        )
        assert gating.detect_cooling_present(coord) is True

    def test_detect_cooling_not_present(self):
        coord = make_coordinator(
            parameters={
                "ID_Einst_MK1Typ_akt": 0,
                "ID_Einst_MK2Typ_akt": 0,
                "ID_Einst_HzMKE3_akt": 0,
            },
        )
        assert gating.detect_cooling_present(coord) is False

    def test_detect_dhw_circulation_pump_unreadable(self):
        """A value that is not a number is no evidence of a ZIP pump."""
        coord = make_coordinator(parameters={"ID_Einst_BWZIP_akt": "n/a"})
        assert gating._detect_dhw_circulation_pump_present(coord) is False


# ===========================================================================
# evaluate_formula
# ===========================================================================


class TestEvaluateFormula:
    """The gate formula evaluator, on the value a register reads."""

    @pytest.mark.parametrize(
        ("value", "formula", "expected"),
        [
            (11, "> 10", True),
            (9, "> 10", False),
            (True, "== True", True),
            (False, "== True", False),
            (False, "== False", True),
            ("true", "== True", True),
            (15, "~ 10", None),
            (11, "invalid", None),
        ],
    )
    def test_formula(self, value, formula, expected):
        assert evaluate_formula(value, formula) is expected

    def test_operator_raising_is_undecided(self):
        def _raise(*_args, **_kwargs):
            raise RuntimeError("operator failed")

        with patch.object(gating, "_FORMULA_OPERATORS", {"==": _raise}):
            assert evaluate_formula(10, "== something") is None


# ===========================================================================
# entity_active
# ===========================================================================


def _fan_variant(description) -> str:
    """Name the three C0184 descriptions apart - two share the key."""
    if description.key == SensorKey.FAN_CONTROL_SIGNAL:
        return "volt"
    if description.entity_registry_enabled_default is False:
        return "unconfirmed"
    return "rpm"


class TestEntityActive:
    @pytest.mark.parametrize(
        ("model", "calculations", "medium", "frequency", "speed"),
        [
            # LP16V (#850): air inverter, running.
            (
                "LP16V",
                {"ID_WEB_Freq_VD": 1301, "ID_WEB_Freq_VD_Max": 55},
                2,
                False,
                True,
            ),
            # LP8V (#881) idle: C0238 drops to 0, the model still decides.
            ("LP8V", {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, True),
            # A listed model reporting another heat source: the Hz sensor
            # only - never both.
            ("LP8V", {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 100}, 0, True, False),
            # A raw code matches too; the list holds code and name.
            (88, {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, True),
            # LW 8 (#913) idle drops C0238 to 0 like the LP8V; the LW 12 is
            # its sibling in the firmware's heat pump type table.
            ("LW 8", {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, True),
            (81, {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, True),
            ("LW 12", {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, True),
            (82, {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, True),
            # An unlisted air inverter: the C0238 fallback.
            (
                "LW SEC",
                {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 120},
                2,
                False,
                True,
            ),
            # An unknown model code decodes to None and rules nothing out: the
            # heat source alone picks the unit.
            (None, {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 105}, 2, False, True),
            # MSW2-9S: brine inverter, idle - the gate must not need a reading.
            (
                "MSW2-9S",
                {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 118},
                0,
                True,
                False,
            ),
            # Fixed-speed air (LD5) and brine (MSW 30) units: neither.
            ("LD5", {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 2, False, False),
            ("MSW 30", {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 0}, 0, False, False),
            # A heat-source medium no corpus inverter reports: still one sensor,
            # the Hz one, whose rpm conversion covers either unit.
            (None, {"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 105}, 1, True, False),
        ],
    )
    def test_compressor_sensors_split_by_heat_source(
        self, model, calculations, medium, frequency, speed
    ):
        """Inverters only. C0231 reads Hz on brine inverters and rpm on air
        ones, and P0975 (heat-source medium) reads 0 on every brine inverter
        and 2 on every air inverter in the corpus, so each pump gets the
        sensor in its controller's own unit (#863). Known air inverter models
        get the rpm sensor whatever C0238 reads, which drops to 0 while an
        LP8V is idle (#881); other models need C0238 > 0."""
        coord = make_coordinator(
            calculations={**calculations, "ID_WEB_Code_WP_akt": model},
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        for key, active in (
            (SensorKey.PUMP_FREQUENCY, frequency),
            (SensorKey.COMPRESSOR_SPEED, speed),
        ):
            assert (
                any(gating.entity_active(coord, d) for d in SENSORS if d.key == key)
                is active
            ), key

    def test_descriptions_sharing_a_key_are_exclusive(self):
        """One key is one unique_id, so for a known model at most one of its
        descriptions may apply. `active_descriptions` would hide an overlap."""
        with patch.object(HeatpumpCode, "codes", dict(HeatpumpCode.codes)):
            update_Luxtronik_HeatpumpCodes()
            models = set(HeatpumpCode.codes.values())
        by_key: dict[str, list] = {}
        for description in SENSORS:
            by_key.setdefault(description.key, []).append(description)
        shared = {key: group for key, group in by_key.items() if len(group) > 1}
        assert {
            SensorKey.COMPRESSOR_SPEED,
            SensorKey.FAN_SPEED,
            SensorKey.PUMP_PWM,
            SensorKey.CIRCULATION_PUMP_PWM,
        } <= set(shared)
        for model, medium, max_frequency in product(models, (0, 1, 2), (0, 105)):
            coord = make_coordinator(
                calculations={
                    "ID_WEB_SoftStand": "V3.92.3",
                    "ID_WEB_Code_WP_akt": model,
                    "ID_WEB_Freq_VD": 0,
                    "ID_WEB_Freq_VD_Max": max_frequency,
                    "ID_WEB_HZIO_VEN": 59,
                    "ID_WEB_HZIO_PWM": 60,
                    "HUP_PWM": 60,
                },
                parameters={"ID_Einst_Medium_Waermequelle": medium},
            )
            for key, group in shared.items():
                active = [d for d in group if gating.entity_active(coord, d)]
                assert len(active) <= 1, (key, model, medium, max_frequency)

    @pytest.mark.parametrize(
        ("model", "max_frequency", "medium", "expected"),
        [
            # LP11V (#874): rpm confirmed against its display.
            ("LP11V", 91, 2, "rpm"),
            # A raw code matches too; the gates list code and name.
            (89, 91, 2, "rpm"),
            # LD9V (#863/#874): the fan's control signal in volts.
            ("LD9V", 105, 2, "volt"),
            # LW SEC 2 (#874): rpm confirmed on its display - a name with spaces.
            ("LW SEC 2", 120, 2, "rpm"),
            # An air inverter whose rpm nobody has confirmed.
            ("LW SEC", 120, 2, "unconfirmed"),
            # LW 8 (#913): rpm confirmed on its display (489 vs 490), and
            # the LW 12 taken with it as its sibling - also on an idle start.
            ("LW 8", 0, 2, "rpm"),
            (81, 0, 2, "rpm"),
            ("LW 12", 0, 2, "rpm"),
            (82, 0, 2, "rpm"),
            # A listed air inverter whose fan rpm nobody has confirmed: the
            # model decides, so an idle start (C0238 = 0) still creates it.
            ("LP21V", 0, 2, "unconfirmed"),
            # An unlisted model still needs C0238 to mark it an inverter.
            ("LW SEC", 0, 2, None),
            # Fixed-speed air (LD5) and a brine inverter: no fan sensor.
            ("LD5", 0, 2, None),
            ("MSW2-9S", 118, 0, None),
        ],
    )
    def test_fan_sensors_split_by_model(self, model, max_frequency, medium, expected):
        """C0184 holds rpm or the fan's control voltage depending on the fan,
        so the model (C0078) decides which sensor a unit gets (#874)."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_HZIO_VEN": 59,
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_Freq_VD_Max": max_frequency,
            },
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        active = {
            _fan_variant(description)
            for description in SENSORS
            if description.luxtronik_key == LC.C0184_FAN_SPEED
            and gating.entity_active(coord, description)
        }
        assert active == ({expected} if expected else set())

    def test_every_model_gets_at_most_one_fan_sensor(self):
        """The three rpm descriptions share the `fan_speed` key, so their gates
        must never both hold - one unique_id, one entity."""
        with patch.object(HeatpumpCode, "codes", dict(HeatpumpCode.codes)):
            update_Luxtronik_HeatpumpCodes()
            models = [*HeatpumpCode.codes, *HeatpumpCode.codes.values()]
        fan_descriptions = [d for d in SENSORS if d.luxtronik_key == LC.C0184_FAN_SPEED]
        for model in models:
            for medium in (0, 1, 2):
                for max_frequency in (0, 105):
                    coord = make_coordinator(
                        calculations={
                            "ID_WEB_HZIO_VEN": 59,
                            "ID_WEB_Code_WP_akt": model,
                            "ID_WEB_Freq_VD_Max": max_frequency,
                        },
                        parameters={"ID_Einst_Medium_Waermequelle": medium},
                    )
                    active = [
                        d for d in fan_descriptions if gating.entity_active(coord, d)
                    ]
                    assert len(active) <= 1, (model, medium, max_frequency)

    @pytest.mark.parametrize(
        ("model", "medium", "expected"),
        [
            # LP5V (#910) and LP8V: both liquid-line sensors.
            ("LP5V", 2, {"target", "temps", "tfl1", "tfl2"}),
            (88, 2, {"target", "temps", "tfl1", "tfl2"}),
            # LD9V: TFL2 reads 0 on both corpus units - not fitted.
            ("LD9V", 2, {"target", "temps", "tfl1"}),
            # LW SEC 2: TFL1 and TFL2 read 0 even while running.
            ("LW SEC 2", 2, {"target", "temps"}),
            # Brine inverter, fixed-speed air unit: none.
            ("MSW2-9S", 0, set()),
            ("LD5", 2, set()),
            # Unknown model: all of them, until its code is added.
            (None, 2, {"target", "temps", "tfl1", "tfl2"}),
        ],
    )
    def test_refrigerant_circuit_sensors_split_by_model(self, model, medium, expected):
        """The #910 sensors exist on known air inverters, and the liquid-line
        ones only where the model has that sensor fitted."""
        coord = make_coordinator(
            calculations={
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_Freq_VD_Soll": 1380,
                "ID_WEB_SEC_TVL_Soll": 32.3,
                "Vapourisation_Temperature": 37,
                "Liquefaction_Temperature": 349,
                "LIN_Temperatur_TFL1": 323,
                "LIN_Temperatur_TFL2": 312,
            },
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        groups = {
            "target": (
                SensorKey.COMPRESSOR_SPEED_TARGET,
                SensorKey.FLOW_IN_TEMPERATURE_TARGET,
            ),
            "temps": (
                SensorKey.EVAPORATION_TEMPERATURE,
                SensorKey.CONDENSATION_TEMPERATURE,
            ),
            "tfl1": (SensorKey.LIQUID_LINE_TEMPERATURE_1,),
            "tfl2": (SensorKey.LIQUID_LINE_TEMPERATURE_2,),
        }
        active = set()
        for name, keys in groups.items():
            states = {
                any(gating.entity_active(coord, d) for d in SENSORS if d.key == key)
                for key in keys
            }
            assert len(states) == 1, name
            if states.pop():
                active.add(name)
        assert active == expected

    @pytest.mark.parametrize(
        ("firmware", "medium", "model", "pump_names"),
        [
            pytest.param("V3.92.3", 2, "LP5V", ["heating_pump_pwm"], id="air"),
            pytest.param("V3.92.3", 0, "SP6V", ["heating_pump_pwm"], id="newer_brine"),
            pytest.param("V3.92.3", 0, 98, ["heating_pump_pwm"], id="raw_code"),
            pytest.param("V3.92.3", 0, "MSW4-16", [None], id="brine"),
            pytest.param("V3.92.3", 1, "MSW4-16", [None], id="ground_water"),
            pytest.param("V1.90.0", 2, "WZS", [], id="series_1_air"),
            pytest.param("V2.89.0", 2, "LD5", [], id="fixed_speed_air"),
            pytest.param("V4.81.3", 2, "LD7", ["heating_pump_pwm"], id="series_4_air"),
            pytest.param("V1.90.0", 0, "SWC", [], id="series_1_brine"),
            pytest.param("V2.90.1", 0, "SWC", [], id="series_2_brine"),
            pytest.param("V4.81.3", 0, "MSW 12", [None], id="series_4_brine"),
        ],
    )
    def test_pump_sensors_follow_the_board(self, firmware, medium, model, pump_names):
        """The HZIO board reports the heating pump in C0183 and nothing in
        C0239-C0243; the MAX-IO board reports the brine pump there and fills
        the other five (#910, #965). Series 1 and 2 never write any of
        the six."""
        max_io_only = {
            "VBO_Temp_Spread_Soll": SensorKey.PUMP_FLOW_DELTA_TARGET,
            "VBO_Temp_Spread_Ist": SensorKey.PUMP_FLOW_DELTA,
            "HUP_PWM": SensorKey.CIRCULATION_PUMP_PWM,
            "HUP_Temp_Spread_Soll": SensorKey.CIRCULATION_PUMP_DELTA_TARGET,
            "HUP_Temp_Spread_Ist": SensorKey.CIRCULATION_PUMP_DELTA,
        }
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": firmware,
                "ID_WEB_HZIO_PWM": 50,
                "ID_WEB_Code_WP_akt": model,
                **dict.fromkeys(max_io_only, 0),
            },
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        active = [d for d in SENSORS if gating.entity_active(coord, d)]
        assert [
            d.translation_key_name for d in active if d.key == SensorKey.PUMP_PWM
        ] == pump_names
        # A list, not a set: circulation_pump_pwm has two exclusive descriptions.
        expected = sorted(max_io_only.values()) if pump_names == [None] else []
        assert (
            sorted(d.key for d in active if d.key in max_io_only.values()) == expected
        )

    def test_device_key_inactive_disables_entity(self):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Zaehler_BetrZeitKue": 0,
            },
        )
        desc = LuxtronikEntityDescription(
            key="test",
            device_key=DeviceKey.cooling,
        )
        assert gating.entity_active(coord, desc) is False

    def test_entity_active_condition_match(self):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Zaehler_BetrZeitHz": 100,
            },
            parameters={"ID_Ba_Hz_akt": "Off"},
        )
        desc = LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P0003_MODE_HEATING,
            exists_when=((LP.P0003_MODE_HEATING, "== Off"),),
        )
        assert gating.entity_active(coord, desc) is True

    def test_entity_active_condition_no_match(self):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Zaehler_BetrZeitHz": 100,
            },
            parameters={"ID_Ba_Hz_akt": "On"},
        )
        desc = LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P0003_MODE_HEATING,
            exists_when=((LP.P0003_MODE_HEATING, "== Off"),),
        )
        assert gating.entity_active(coord, desc) is False

    def test_entity_active_false_for_disabled_group(self):
        """A group switched off in the options dialog (#880) does not exist,
        while the unit still supports it."""
        coord = make_coordinator()
        coord.config_entry = MagicMock(
            options={CONF_DISABLED_ENTITY_GROUPS: ["schedules_dhw"]}
        )
        desc = LuxtronikEntityDescription(
            key="test", entity_group=EntityGroup.SCHEDULES_DHW
        )
        assert gating.entity_active(coord, desc) is False
        assert gating.entity_supported(coord, desc) is True

    def test_entity_active_ignores_other_groups(self):
        coord = make_coordinator()
        coord.config_entry = MagicMock(
            options={CONF_DISABLED_ENTITY_GROUPS: ["schedules_dhw"]}
        )
        desc = LuxtronikEntityDescription(
            key="test", entity_group=EntityGroup.SCHEDULES_HEATING
        )
        assert gating.entity_active(coord, desc) is True

    def test_entity_active_without_config_entry(self):
        """No config entry (direct construction) means nothing is switched off."""
        coord = make_coordinator()
        assert coord.config_entry is None
        desc = LuxtronikEntityDescription(
            key="test", entity_group=EntityGroup.SCHEDULES_DHW
        )
        assert gating.entity_active(coord, desc) is True

    @pytest.mark.parametrize(("min_minor", "active"), [("80.0", True), ("91.0", False)])
    def test_incompatible_firmware_means_no_entity(self, min_minor, active):
        """A firmware outside the description's bounds stops it existing:
        P0002/P0105 and the P0110 variants rely on this to never both exist."""
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        desc = LuxtronikEntityDescription(
            key="test", min_firmware_version_minor=Version(min_minor)
        )
        assert gating.entity_active(coord, desc) is active

    def test_last_defrost_needs_a_populated_register(self):
        """P1119 is 0 on every V1/V2 and brine unit in the corpus and absent
        on old firmware; only V3 air units hold a timestamp. The datatype
        maps 0 to None, so the generic formula path (which treats None as
        "not returned") is the whole gate - no special case needed.
        """
        from datetime import UTC, datetime

        description = next(d for d in SENSORS if d.key == SensorKey.LAST_DEFROST)
        assert description.exists_when

        never = make_coordinator(parameters={"LAST_DEFROST_TIMESTAMP": None})
        assert gating.entity_active(never, description) is False
        absent = make_coordinator(parameters={})
        assert gating.entity_active(absent, description) is False
        defrosted = make_coordinator(
            parameters={
                "LAST_DEFROST_TIMESTAMP": datetime(2025, 7, 22, 13, 29, tzinfo=UTC)
            }
        )
        assert gating.entity_active(defrosted, description) is True

    def test_last_defrost_raw_zero_through_the_real_datatype(self):
        """Pins the two halves together: a raw 0 really decodes to the None
        the gate acts on, and a raw epoch really passes it."""
        from luxtronik.parameters import Parameters

        from custom_components.luxtronik2.lux_overrides import (
            update_Luxtronik_Parameters,
        )

        update_Luxtronik_Parameters()
        datatype = Parameters.parameters[1119]
        description = next(d for d in SENSORS if d.key == SensorKey.LAST_DEFROST)
        for raw, expected in ((0, False), (1753190960, True)):
            coord = make_coordinator(
                parameters={"LAST_DEFROST_TIMESTAMP": datatype.from_heatpump(raw)}
            )
            assert gating.entity_active(coord, description) is expected, raw

    def test_exhaust_air_temperature_needs_a_wired_sensor(self):
        """Two LWC407s (#729, #807) run a ventilation module whose exhaust
        channel is not wired: the register sits on the controller's 5.0
        placeholder for days while supply air drifts. The ventilation device
        still exists on the live supply channel, but the exhaust sensor must
        not - a flat 5 C the controller's own display never shows is not a
        reading. Supply air is deliberately not gated: it can genuinely pass
        through 5.0 after heat recovery on a cold morning, and no unwired
        supply channel has been reported.
        """
        exhaust = next(
            d for d in SENSORS if d.key == SensorKey.VENTILATION_EXHAUST_AIR_TEMPERATURE
        )
        supply = next(
            d for d in SENSORS if d.key == SensorKey.VENTILATION_SUPPLY_AIR_TEMPERATURE
        )
        unwired = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 22.4,
                "ID_WEB_Temp_Lueftung_Abluft": 5.0,
            }
        )
        assert gating.device_key_active(unwired, DeviceKey.ventilation) is True
        assert gating.entity_active(unwired, exhaust) is False
        assert gating.entity_active(unwired, supply) is True

        wired = make_coordinator(
            calculations={
                "ID_WEB_Temp_Lueftung_Zuluft": 5.0,
                "ID_WEB_Temp_Lueftung_Abluft": 21.2,
            }
        )
        assert gating.entity_active(wired, exhaust) is True
        assert gating.entity_active(wired, supply) is True

    @staticmethod
    def _twin_description() -> LuxtronikEntityDescription:
        return LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P1015_HEAT_AMOUNT_HEATING_2,
            device_key=DeviceKey.heating,
            exists_when=((LP.P1010_IS_TWIN, "!= 0"),),
        )

    def test_entity_active_reads_another_register(self):
        """The formula may judge another register than the entity's own
        register, so a description can declare "exists only if some other
        register says so" without a gate of its own in this class. Here the
        own register counts, but P1010 says single unit - the entity must not
        exist (#815).
        """
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={"ID_Einst_isTwin": False, "ID_Waermemenge_Hz_2": 5.0},
        )
        assert gating.entity_active(coord, self._twin_description()) is False

    def test_compressor_2_counters_inactive_on_single_unit(self):
        """Every non-twin pump in the diagnostics corpus returns the whole
        compressor-2 block, reading 0, so presence alone would give each of
        them four dead energy sensors. P1010 decides instead (#815).
        """
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={"ID_Einst_isTwin": False, "ID_Waermemenge_Hz_2": 0.0},
        )
        assert gating.entity_active(coord, self._twin_description()) is False

    def test_compressor_2_counters_active_on_twin_unit(self):
        """The #782 LD7 reads isTwin = 1 and counts on 1015-1018."""
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={"ID_Einst_isTwin": True, "ID_Waermemenge_Hz_2": 108029.76},
        )
        assert gating.entity_active(coord, self._twin_description()) is True

    def test_entity_active_ignores_own_register_value(self):
        """A twin whose compressor-2 counter still reads 0 (fresh install, no
        DHW cycle yet) must still get the entity: the gate is P1010, not the
        counter moving.
        """
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={"ID_Einst_isTwin": True, "ID_Waermemenge_Hz_2": 0.0},
        )
        assert gating.entity_active(coord, self._twin_description()) is True

    @staticmethod
    def _two_condition_description() -> LuxtronikEntityDescription:
        return LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P1015_HEAT_AMOUNT_HEATING_2,
            exists_when=(
                (LP.P1010_IS_TWIN, "!= 0"),
                (LP.P0033_ROOM_THERMOSTAT_TYPE, "!= 0"),
            ),
        )

    @pytest.mark.parametrize(
        ("twin", "thermostat", "active"),
        [(True, 4, True), (True, 0, False), (False, 4, False), (False, 0, False)],
    )
    def test_entity_active_conditions_must_all_hold(self, twin, thermostat, active):
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={
                "ID_Einst_isTwin": twin,
                "ID_Einst_RFVEinb_akt": thermostat,
                "ID_Waermemenge_Hz_2": 5.0,
            },
        )
        assert gating.entity_active(coord, self._two_condition_description()) is active

    @pytest.mark.parametrize(("twin", "active"), [(True, True), (False, False)])
    def test_unparsable_condition_does_not_decide(self, twin, active):
        """An unparsable formula only logs a warning, as with a single
        condition: the others still decide. The guard tests keep such a
        formula out of the predefined descriptions."""
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={
                "ID_Einst_isTwin": twin,
                "ID_Einst_RFVEinb_akt": 4,
                "ID_Waermemenge_Hz_2": 5.0,
            },
        )
        description = LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P1015_HEAT_AMOUNT_HEATING_2,
            exists_when=(
                (LP.P1010_IS_TWIN, "!= 0"),
                (LP.P0033_ROOM_THERMOSTAT_TYPE, "bogus"),
            ),
        )
        assert gating.entity_active(coord, description) is active

    def test_entity_active_condition_on_absent_register_fails(self):
        """Any register a gate names that the controller did not return fails
        the gate, not only the first one (#738)."""
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={"ID_Einst_isTwin": True, "ID_Waermemenge_Hz_2": 5.0},
        )
        assert gating.entity_active(coord, self._two_condition_description()) is False

    def test_entity_active_gate_needs_the_own_register(self):
        """A passing gate does not create an entity whose own register the
        controller did not return (#738). The twin description stands in for
        any declared gate. The real case is diagnostics/200927_014f: it
        returns P1030 but its parameter block stops before 1120, so with Smart
        Grid on it would get three permanently unknown, unwritable offset
        entities. This is the only test that tells this rule apart from the
        gate-register one, so it is not a duplicate.
        """
        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitHz": 100},
            parameters={"ID_Einst_isTwin": True},
        )
        assert gating.entity_active(coord, self._twin_description()) is False

    @staticmethod
    def _circulation_descriptions() -> list[LuxtronikEntityDescription]:
        """Every circulation entity: schedule blocks, program select, cycle times."""
        from custom_components.luxtronik2.select_entities_predefined import (
            SELECT_ENTITIES,
        )
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        keys = {
            SensorKey.TIMER_CIRCULATION_PROGRAM,
            SensorKey.CIRCULATION_ON_TIME,
            SensorKey.CIRCULATION_OFF_TIME,
        }
        found = [
            d
            for d in [*TIMER_SCHEDULE_ENTITIES, *SELECT_ENTITIES, *NUMBER_SENSORS]
            if d.key in keys or d.key.startswith("timer_circulation_schedule_")
        ]
        # 10 schedule blocks + select + two cycle times
        assert len(found) == 13
        return found

    @staticmethod
    def _circulation_coordinator(p0085: int) -> LuxtronikCoordinator:
        return make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitBW": 100},
            parameters={
                "ID_Einst_BWZIP_akt": p0085,
                "ID_Einst_SuZIP_akt": "week",
                "ID_Einst_Zirk_Ein_akt": 5,
                "ID_Einst_Zirk_Aus_akt": 5,
            },
        )

    def test_circulation_entities_exist_when_the_output_is_zip(self):
        """P0085 = 0 is "Warmwasser 2: ZIP" - every corpus unit reads it (#310)."""
        coord = self._circulation_coordinator(0)
        for description in self._circulation_descriptions():
            assert gating.entity_active(coord, description) is True, description.key

    def test_circulation_entities_absent_when_the_output_is_blp(self):
        """On BLP the output charges the DHW tank and the controller hides its
        circulation menu, so the integration offers none of it either.
        """
        coord = self._circulation_coordinator(1)
        for description in self._circulation_descriptions():
            assert gating.entity_active(coord, description) is False, description.key

    def test_unreadable_circulation_selector_freezes_its_schedule(self):
        """A selector that decodes to None this poll must freeze its circuit.

        The circulation blocks name P0506 as their own register for the
        declared gate, so `entity_active` alone reads the same None as "not
        active" - which would disable the blocks and reload the entry on the
        next good poll. The selector check has to run first. Real coordinator,
        not a mocked `entity_active`, because the interaction is the bug.
        """
        from custom_components.luxtronik2.text import _active_schedule_descriptions

        coord = make_coordinator(
            calculations={"ID_WEB_Zaehler_BetrZeitBW": 100},
            parameters={
                "ID_Einst_BWZIP_akt": 0,
                "ID_Einst_SuZIP_akt": None,
                "ID_Einst_SUBW_akt2": "week",
                # No ventilation module: P895 reads 0, which decodes to None
                # on every poll and must not count as "unreadable".
                "ID_Einst_SuLuf_akt": None,
            },
        )
        assert gating.has_ventilation(coord) is False
        # As after setup: the circulation device was registered.
        coord.device_infos[DeviceKey.circulation_pump] = MagicMock()
        active, unreadable = _active_schedule_descriptions(coord, coord.data)
        assert unreadable == {"ID_Einst_SuZIP_akt"}
        assert [d.key for d in active] == [SensorKey.TIMER_DHW_SCHEDULE_WEEK]

    def test_entity_active_condition_zero_is_not_absent(self):
        """A register reading 0.0 is present - the formula decides, not the None check.

        A formula that 0.0 satisfies is the only way to tell the two apart: an
        active entity here is reachable only if 0.0 reached the evaluator rather
        than short-circuiting on the absent-register check.
        """
        desc = LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P0001_HEATING_TARGET_CORRECTION,
            exists_when=((LP.P0001_HEATING_TARGET_CORRECTION, "== 0.0"),),
        )
        coord = make_coordinator(parameters={"ID_Einst_WK_akt": 0.0})
        assert gating.entity_active(coord, desc) is True

    def test_entity_active_condition_nonzero_creates_entity(self):
        """A register with a real reading passes the formula and gets an entity."""
        desc = LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LP.P0001_HEATING_TARGET_CORRECTION,
            exists_when=((LP.P0001_HEATING_TARGET_CORRECTION, "!= 0.0"),),
        )
        coord = make_coordinator(parameters={"ID_Einst_WK_akt": 12.3})
        assert gating.entity_active(coord, desc) is True


class TestInverterControlGates:
    """Registers only one inverter control applies (#941), per firmware.

    The manual DHW frequency (P1045) is read only by the MSW brine inverter
    control; an LD9V charges DHW at a fixed heating power and ignores it. The
    thermal power limitation (P1175-P1179) only exists in the second inverter
    generation (LW 8/12, LW V4, LP...V, SP...V); the LD9V and the MSW ignore it.
    Every unit with a long enough block returns the registers, so the model
    decides.
    """

    _THERMAL_LIMIT_KEYS = (
        SensorKey.THERMAL_POWER_LIMITATION_SWITCH,
        SensorKey.THERMAL_POWER_LIMIT_HEATING,
        SensorKey.THERMAL_POWER_LIMIT_WATER,
        SensorKey.THERMAL_POWER_LIMIT_COOLING,
    )

    @staticmethod
    def _active(model: Any, key: SensorKey) -> bool:
        coord = make_coordinator(
            calculations={"ID_WEB_Code_WP_akt": model},
            # Every register returned, as on a unit with a full block.
            parameters={
                "ID_Einst_P155_DHW_Freq": 0,
                "THERMAL_POWER_LIMIT_SWITCH": False,
                "THERMAL_POWER_LIMIT_HEATING": 0,
                "THERMAL_POWER_LIMIT_WATER": 0,
                "THERMAL_POWER_LIMIT_COOLING": 0,
            },
        )
        descriptions = [d for d in (*NUMBER_SENSORS, *SWITCHES) if d.key == key]
        assert descriptions, key
        # The DHW frequency sits on the hot water device; fit one.
        with patch.object(gating, "has_domestic_water", return_value=True):
            return any(gating.entity_active(coord, d) for d in descriptions)

    @pytest.mark.parametrize(
        ("model", "dhw_frequency", "thermal_limit"),
        [
            # The #941 report: an LD9V ignores both.
            ("LD9V", False, False),
            # MSW brine inverters, by name and by raw code; #674 confirmed
            # the DHW frequency on an MSW4-16.
            ("MSW4-16", True, False),
            (75, True, False),
            ("MSW1-4S", True, False),
            # A fixed-speed MSW has no inverter to set.
            ("MSW 10S", False, False),
            # Hybrox 16 = LP16V (#819); #680 confirmed its thermal limits.
            ("LP16V", False, True),
            (90, False, True),
            ("LW 8", False, True),
            ("SP12V", False, True),
            # Air inverters of other controls.
            ("LW SEC 2", False, False),
            ("LD2AG", False, False),
            # An unknown model code decodes to None and keeps both.
            (None, True, True),
        ],
    )
    def test_model_decides(self, model, dhw_frequency, thermal_limit):
        assert self._active(model, SensorKey.DHW_MANUAL_FREQUENCY) is dhw_frequency
        for key in self._THERMAL_LIMIT_KEYS:
            assert self._active(model, key) is thermal_limit, key

    @pytest.mark.parametrize(
        "models",
        [
            MSW_INVERTER_MODELS,
            HPGEN2_MODELS,
            HPGEN2_BRINE_MODELS,
            HZIO_INVERTER_MODELS,
            NON_REVERSING_BRINE_MODELS,
            OTHER_AIR_INVERTER_MODELS,
        ],
    )
    def test_lists_pair_each_code_with_its_name(self, models):
        """A gate matches the raw code or the decoded name, so each list
        carries both: the names a unit decodes to, and nothing else."""
        with patch.object(HeatpumpCode, "codes", dict(HeatpumpCode.codes)):
            update_Luxtronik_HeatpumpCodes()
            codes = dict(HeatpumpCode.codes)
        items = models.split(",")
        listed_codes = {int(item) for item in items if item.isdigit()}
        listed_names = {item for item in items if not item.isdigit()}
        assert {codes[code] for code in listed_codes} == listed_names


def test_every_hzio_inverter_is_listed_as_air_or_brine():
    """A model missing here gets no compressor or fan speed. By name: the
    newest air inverters are listed without their code."""

    def names(*lists: str) -> list[str]:
        return [m for m in ",".join(lists).split(",") if not m.isdigit()]

    listed = names(AIR_INVERTER_MODELS, OTHER_AIR_INVERTER_MODELS, HPGEN2_BRINE_MODELS)
    assert sorted(listed) == sorted(names(HZIO_INVERTER_MODELS))


class TestRefrigerantCircuitByModel:
    """The reversing valve and the suction (evaporator) sensor per model."""

    @pytest.mark.parametrize(
        ("model", "defrost_valve", "suction_evaporator"),
        [
            pytest.param("MSW4-16", False, False, id="msw_inverter"),
            pytest.param(60, False, False, id="msw_10_raw_code"),
            pytest.param("SWC", False, False, id="series_1_brine"),
            # May be reversible, so it keeps the valve.
            pytest.param("SP6V", True, False, id="newer_brine"),
            pytest.param("LP8V", True, False, id="newer_air"),
            pytest.param("LD9V", True, True, id="air"),
            pytest.param("E-LD9", True, True, id="fixed_speed_air"),
            pytest.param("LWC407", True, True, id="series_1_air"),
            # A code the integration can't decode rules nothing out (#983).
            pytest.param(None, True, True, id="unknown_code"),
        ],
    )
    def test_model_decides(self, model, defrost_valve, suction_evaporator):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.92.3",
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_AVout": False,
                "ID_WEB_LIN_HD": 8.9,
                "ID_WEB_LIN_ANSAUG_VERDAMPFER": 0.0,
            }
        )
        valve = next(d for d in BINARY_SENSORS if d.key == SensorKey.DEFROST_VALVE)
        suction = next(
            d for d in SENSORS if d.key == SensorKey.SUCTION_EVAPORATOR_TEMPERATURE
        )
        assert coord.entity_active(valve) is defrost_valve
        assert coord.entity_active(suction) is suction_evaporator


class TestUnknownModelCode:
    """A model code missing from `lux_overrides` decodes to None. It opens
    every model gate: an entity too many goes once the code is added, while a
    missing one breaks a dashboard (#983)."""

    @staticmethod
    def _created(medium: int, firmware: str = "V3.93.0") -> list:
        """The sensors setup creates on an inverter of unknown model."""
        registers: dict[str, dict] = {"parameters": {}, "calculations": {}}
        for description in SENSORS:
            for key in (
                description.luxtronik_key,
                *(key for key, _ in description.exists_when),
            ):
                group, _, name = str(key).partition(".")
                if group in registers:
                    registers[group][name] = 1
        registers["parameters"]["ID_Einst_Medium_Waermequelle"] = medium
        registers["calculations"] |= {
            "ID_WEB_SoftStand": firmware,
            "ID_WEB_Code_WP_akt": None,
        }
        return active_descriptions(make_coordinator(**registers), SENSORS)

    @pytest.mark.parametrize("medium", [0, 1, 2])
    def test_one_entity_per_key(self, medium):
        """Descriptions sharing a key tell models apart, so an unknown model
        matches several; they share a unique_id too."""
        keys = [description.key for description in self._created(medium)]
        assert {SensorKey.FAN_SPEED, SensorKey.PUMP_PWM} <= set(keys)
        assert len(keys) == len(set(keys))

    def test_gets_the_description_of_the_recent_models(self):
        created = {d.key: d for d in self._created(0)}
        # rpm, as confirmed on the LP...V: enabled.
        assert created[SensorKey.FAN_SPEED].entity_registry_enabled_default
        # The HZIO board's heating pump, as on the SP...V.
        pump = created[SensorKey.PUMP_PWM]
        assert pump.translation_key_name == "heating_pump_pwm"
        assert pump.factor == 0.1

    def test_other_gates_still_apply(self):
        """Series 2 never writes the pump PWM, whatever the model."""
        keys = {d.key for d in self._created(0, firmware="V2.90.1")}
        assert SensorKey.PUMP_PWM not in keys


class TestSeries3And4OnlySettings:
    """Settings no series 1 or 2 control code reads (V1.88.3, V1.90.1,
    V2.88.3, V2.90.1).

    Series 4 keeps them: V4.81.3 reads the pump settings (its block ends
    before the power limit).

    V1.88.3, V1.90.x and V2.90.x units return the power limit registers, and
    series 1 and 2 units return the P155 pump settings (mostly 0), so only the
    controller generation tells.
    """

    @staticmethod
    def _active(firmware: str, key: SensorKey) -> bool:
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": firmware,
                "ID_WEB_Code_WP_akt": "MSW 10",
            },
            parameters={
                "POWER_LIMIT_SWITCH": False,
                "ELECTRICAL_POWER_LIMIT_VALUE": 0.0,
                "ID_Einst_P155_PumpHeat_Max": 0,
                "ID_Einst_P155_PumpHeatCtrl": 0,
            },
        )
        descriptions = [d for d in (*NUMBER_SENSORS, *SWITCHES) if d.key == key]
        assert descriptions, key
        return any(gating.entity_active(coord, d) for d in descriptions)

    @pytest.mark.parametrize(
        "key",
        [
            SensorKey.ELECTRICAL_POWER_LIMITATION_SWITCH,
            SensorKey.ELECTRICAL_POWER_LIMITATION_VALUE,
            SensorKey.HEATING_MAXIMUM_CIRCULATION_PUMP_SPEED,
            SensorKey.PUMP_HEAT_CONTROL,
        ],
    )
    @pytest.mark.parametrize(
        ("firmware", "active"),
        [
            ("V2.90.1", False),
            ("V2.88.3", False),
            ("V3.92.3", True),
            # V1 shows the pump settings in a menu only; a V1.90.0 unit's
            # P1032 = 40 was set there and is never applied.
            ("V1.90.1", False),
            ("V1.90.0", False),
            # Buderus B1.xx parses as series 1, and predates both features.
            ("B1.52", False),
            # V4.81.3 reads the pump settings in its HZ-IO pump control; its
            # block ends at 1152, before the power limit.
            ("V4.81.3", True),
        ],
    )
    def test_series_decides(self, key, firmware, active):
        assert self._active(firmware, key) is active


class TestHeatingPumpMaximumByModel:
    """The heating pump's maximum speed (P1032). The HZ-IO pump control
    (V3.89.3, V3.92.3, V4.81.3) uses a fixed 100 % on an inverter unit; the
    MAX-IO control of the MSW applies the setting, inverter or not."""

    @pytest.mark.parametrize(
        ("model", "maximum"),
        [
            ("LD9V", False),
            ("LW SEC", False),
            ("LW SEC 2", False),
            ("LW 8", False),
            ("LW V4", False),
            ("LP8V", False),
            ("SP6V", False),
            ("MSW4-16", True),
            ("MSW 10", True),
            ("LD7", True),
        ],
    )
    def test_model_decides(self, model, maximum):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.92.3",
                "ID_WEB_Code_WP_akt": model,
            },
            parameters={
                "ID_Einst_P155_PumpHeat_Max": 100,
                "ID_Einst_P155_PumpHeatCtrl": 1,
            },
        )

        def active(key: SensorKey) -> bool:
            return any(
                gating.entity_active(coord, d)
                for d in (*NUMBER_SENSORS, *SWITCHES)
                if d.key == key
            )

        assert active(SensorKey.HEATING_MAXIMUM_CIRCULATION_PUMP_SPEED) is maximum
        # Every board reads automatic / manual.
        assert active(SensorKey.PUMP_HEAT_CONTROL)

    def test_range_is_the_controllers_own(self):
        """The controller's menu offers 50-100 % (V3.89.3)."""
        (descr,) = (
            d
            for d in NUMBER_SENSORS
            if d.key == SensorKey.HEATING_MAXIMUM_CIRCULATION_PUMP_SPEED
        )
        assert (descr.native_min_value, descr.native_max_value) == (50, 100)


class TestHeatSourceAndEfficiencyPumpByModel:
    """The minimum heat source temperature (P0093) and the efficiency pump
    switch (P0869).

    The source monitoring stops a brine or water unit below P0093 and skips
    every air model (V1.88.3, V2.88.3, V3.89.3, V3.92.3, V4.81.3). The pump
    control reads P0869 only without an expansion board, which every inverter has
    (V3.89.3, V3.92.3, V4.81.3).
    """

    @pytest.mark.parametrize(
        ("model", "source_minimum", "efficiency_pump"),
        [
            pytest.param("MSW4-16", True, False, id="msw_inverter"),
            pytest.param("SP6V", True, False, id="newer_brine_inverter"),
            pytest.param("LP8V", False, False, id="newer_air_inverter"),
            pytest.param("LD9V", False, False, id="air_inverter"),
            pytest.param("MSW 10", True, True, id="brine_fixed_speed"),
            pytest.param("WZS", True, True, id="brine_that_reads_air"),
            pytest.param("WW1", True, True, id="water"),
            pytest.param("LD7", False, True, id="air_fixed_speed"),
            pytest.param("LWC407", False, True, id="air_that_reads_brine"),
        ],
    )
    def test_model_decides(self, model, source_minimum, efficiency_pump):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.92.3",
                "ID_WEB_Code_WP_akt": model,
            },
            parameters={
                "ID_Einst_TWQmin_akt": -9.0,
                "ID_Einst_Effizienzpumpe_akt": True,
            },
        )
        (minimum,) = (
            d
            for d in NUMBER_SENSORS
            if d.key == SensorKey.HEAT_SOURCE_INPUT_TEMPERATURE_MIN
        )
        (pump,) = (d for d in SWITCHES if d.key == SensorKey.EFFICIENCY_PUMP)
        assert gating.entity_active(coord, minimum) is source_minimum
        assert gating.entity_active(coord, pump) is efficiency_pump


class TestExtraDhwOnSeries2And3:
    """The extra hot water settings (P1146/P1147): no series 1 code reads
    them (V1.88.3, V1.90.1), nor series 4 code (V4.81.3); V2.90.1 does.
    V1.90.x returns them at their defaults, V4.81.3 as 0.0, V1.73 with
    unrelated values (650 / 7200).
    """

    @staticmethod
    def _active(firmware: str, key: SensorKey) -> bool:
        coord = make_coordinator(
            calculations={"ID_WEB_SoftStand": firmware},
            parameters={"Extra_DHW_target_temp": 55.0, "Extra_DHW_duration": 2.0},
        )
        descriptions = [d for d in NUMBER_SENSORS if d.key == key]
        assert descriptions, key
        # The settings sit on the hot water device; fit one.
        with patch.object(gating, "has_domestic_water", return_value=True):
            return any(gating.entity_active(coord, d) for d in descriptions)

    @pytest.mark.parametrize(
        "key", [SensorKey.EXTRA_DHW_TARGET_TEMPERATURE, SensorKey.EXTRA_DHW_DURATION]
    )
    @pytest.mark.parametrize(
        ("firmware", "active"),
        [
            ("V1.90.1", False),
            ("V1.73", False),
            # Buderus B1.xx parses as series 1.
            ("B1.52", False),
            ("V2.90.1", True),
            ("V3.92.3", True),
            # No series 4 code reads them either (V4.81.3 returns 0.0).
            ("V4.81.3", False),
        ],
    )
    def test_series_decides(self, key, firmware, active):
        assert self._active(firmware, key) is active


class TestNotOnSeries4Settings:
    """Settings no series 4 code reads (V4.81.3, a separate code line): the
    Smart Grid offsets (P1120-P1122). V4 reads the mode, P1030, but never the
    offsets; series 1-3 read them.
    """

    @staticmethod
    def _active(firmware: str, key: SensorKey) -> bool:
        coord = make_coordinator(
            calculations={"ID_WEB_SoftStand": firmware},
            parameters={
                # An undocumented mode code counts as on.
                "ID_Einst_SmartGrid": 1,
                "SMART_GRID_HEATING_REDUCTION": -2.0,
                "SMART_GRID_HEATING_INCREASE": 2.0,
                "SMART_GRID_DHW_INCREASE": 2.0,
            },
        )
        descriptions = [d for d in NUMBER_SENSORS if d.key == key]
        assert descriptions, key
        # The DHW offset also needs the hot water device.
        with patch.object(gating, "has_domestic_water", return_value=True):
            return any(gating.entity_active(coord, d) for d in descriptions)

    @pytest.mark.parametrize(
        "key",
        [
            SensorKey.SMART_GRID_HEATING_REDUCTION,
            SensorKey.SMART_GRID_HEATING_INCREASE,
            SensorKey.SMART_GRID_DHW_INCREASE,
        ],
    )
    @pytest.mark.parametrize(
        ("firmware", "active"),
        [
            ("V4.81.3", False),
            ("V1.90.1", True),
            ("B1.52", True),
            ("V2.90.1", True),
            ("V3.92.3", True),
        ],
    )
    def test_series_decides(self, key, firmware, active):
        assert self._active(firmware, key) is active


class TestEnergyInputOnlyOnceItCounts:
    """The heating and DHW energy input (P1136/P1137) are lifetime counters.
    A controller that never fills them returns 0.0 for good: every V4 unit
    (V4.81.3 has no code for them) and the series 1 units in the corpus.
    """

    @staticmethod
    def _active(key: SensorKey, value: float) -> bool:
        register = {
            SensorKey.HEAT_ENERGY_INPUT: "HEAT_ENERGY_INPUT",
            SensorKey.DHW_ENERGY_INPUT: "DHW_ENERGY_INPUT",
        }[key]
        coord = make_coordinator(
            calculations={"ID_WEB_SoftStand": "V3.92.3"},
            parameters={register: value},
        )
        (description,) = [d for d in SENSORS if d.key == key]
        with patch.object(gating, "has_domestic_water", return_value=True):
            return gating.entity_active(coord, description)

    @pytest.mark.parametrize(
        "key", [SensorKey.HEAT_ENERGY_INPUT, SensorKey.DHW_ENERGY_INPUT]
    )
    @pytest.mark.parametrize(("value", "active"), [(0.0, False), (12.5, True)])
    def test_counter_decides(self, key, value, active):
        assert self._active(key, value) is active


class TestHeatAmountOnSeries1:
    """The heat amounts (C0151, C0152, C0154): series 1 leaves them at 0
    without a heat meter. The later series count on every unit, so a new one
    keeps the sensors before it has heated."""

    @pytest.mark.parametrize(
        ("firmware", "heating", "exists"),
        [
            pytest.param("V1.90.0", 0.0, False, id="series_1_no_meter"),
            pytest.param("V1.90.0", 145456.1, True, id="series_1_with_meter"),
            pytest.param("B1.52", 7423.5, True, id="buderus_with_meter"),
            pytest.param("V2.89.0", 0.0, True, id="series_2_new"),
            pytest.param("V3.92.1", 0.0, True, id="series_3_new"),
            pytest.param("V4.81.3", 0.0, True, id="series_4_new"),
            pytest.param("invalid", 0.0, True, id="unreadable_firmware"),
        ],
    )
    def test_exists_once(self, firmware, heating, exists):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": firmware,
                "ID_WEB_WMZ_Heizung": heating,
                # Hot water never made, "since" total just reset: neither
                # says the meter is missing.
                "ID_WEB_WMZ_Brauchwasser": 0.0,
                "ID_WEB_WMZ_Seit": 0.0,
            }
        )
        with patch.object(gating, "has_domestic_water", return_value=True):
            for key in (
                SensorKey.HEAT_AMOUNT_HEATING,
                SensorKey.DHW_HEAT_AMOUNT,
                SensorKey.HEAT_AMOUNT_COUNTER,
            ):
                active = [d for d in SENSORS if d.key == key and coord.entity_active(d)]
                assert len(active) == exists, key


class TestGateOnUnsetKey:
    """A derived entity (no register of its own) may declare a gate."""

    @staticmethod
    def _supported(is_twin: int) -> bool:
        coord = make_coordinator(parameters={"ID_Einst_isTwin": is_twin})
        descr = LuxtronikSensorDescription(
            key=SensorKey.STATUS,
            exists_when=((LP.P1010_IS_TWIN, "!= 0"),),
        )
        return gating.entity_supported(coord, descr)

    def test_gate_on_unset_key_decided_by_gate_alone(self):
        assert self._supported(1) is True
        assert self._supported(0) is False


class TestGateConditionFails:
    """Only a condition that was read and evaluated to False counts (#880)."""

    def test_read_and_false(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": "LD7"})
        assert (
            gating.gate_condition_fails(coord, LC.C0078_MODEL_CODE, "in LP8V,LD9V")
            is True
        )

    def test_read_and_true(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": "LP8V"})
        assert (
            gating.gate_condition_fails(coord, LC.C0078_MODEL_CODE, "in LP8V,LD9V")
            is False
        )

    def test_register_not_returned(self):
        coord = make_coordinator(calculations={})
        assert (
            gating.gate_condition_fails(coord, LC.C0078_MODEL_CODE, "in LP8V") is False
        )

    def test_unparsable_formula(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": 3})
        assert gating.gate_condition_fails(coord, LC.C0078_MODEL_CODE, "~~ 3") is False


class TestFormulaInOperator:
    """`in a,b,...` is `==` against each item, with the same coercions."""

    def test_matches_a_raw_code(self):
        assert evaluate_formula(3, "in 3,4,cooling") is True

    def test_matches_a_decoded_name(self):
        assert evaluate_formula("cooling", "in 3,4,cooling") is True

    def test_matches_a_float_code(self):
        assert evaluate_formula(4.0, "in 3,4") is True

    def test_misses(self):
        assert evaluate_formula(2, "in 3,4,cooling") is False
        assert evaluate_formula("load", "in 3,4,cooling") is False

    def test_items_may_hold_spaces(self):
        """Model names such as "LW SEC 2" hold spaces; only commas separate
        items, and the space after a comma is ignored."""
        assert evaluate_formula("LW SEC 2", "in 85,LW SEC 2") is True
        assert evaluate_formula("LW SEC", "in 85,LW SEC 2") is False
        assert evaluate_formula(4, "in 3, 4") is True
        assert evaluate_formula("LW SEC 2", "not_in LP11V, LW SEC 2") is False

    def test_not_in_is_the_negation(self):
        assert evaluate_formula(3, "not_in 3,4,cooling") is False
        assert evaluate_formula("cooling", "not_in 3,cooling") is False
        assert evaluate_formula(2, "not_in 3,4,cooling") is True
        assert evaluate_formula("load", "not_in 3,cooling") is True


class TestFormulaExists:
    """`exists` holds for any value the controller returned, whatever it is."""

    def test_holds_for_any_returned_value(self):
        """Zero, False, a negative reading and a decoded name all count:
        none of them says anything about whether the register is there."""
        for value in (0, 0.0, False, -350.0, "off", "automatic"):
            assert evaluate_formula(value, "exists") is True, value

    def test_fails_for_a_register_not_returned(self):
        assert evaluate_formula(None, "exists") is False

    def test_surrounding_whitespace_is_ignored(self):
        assert evaluate_formula(1, " exists ") is True

    def _gated_on_own_register(self, value):
        calculations = {} if value is None else {"Heat_Output": value}
        coord = make_coordinator(calculations=calculations)
        desc = LuxtronikEntityDescription(
            key="test",
            luxtronik_key=LC.C0257_CURRENT_HEAT_OUTPUT,
            exists_when=((LC.C0257_CURRENT_HEAT_OUTPUT, "exists"),),
        )
        return gating.entity_active(coord, desc)

    def test_entity_is_created_whatever_its_register_reads(self, caplog):
        """A negative heat output at setup must not hide the sensor. The
        formula must be understood, not fall through to True as an
        unparsable one does after logging a warning."""
        with caplog.at_level("WARNING"):
            assert self._gated_on_own_register(-350.0) is True
            assert self._gated_on_own_register(0) is True
        assert "gate formula" not in caplog.text

    def test_entity_is_not_created_without_its_register(self):
        """A short block (V1.73) ends before the register (#738)."""
        assert self._gated_on_own_register(None) is False


def _number(key: SensorKey):
    return next(d for d in NUMBER_SENSORS if d.key == key)


class TestDeviceGate:
    """`device_gate` makes an entity also need another device to be present.

    An entity whose own device has no gate (energy management) can still
    depend on one that does, e.g. the Smart Grid DHW offset on hot water.
    """

    @staticmethod
    def _description(**kwargs: Any) -> LuxtronikEntityDescription:
        return LuxtronikEntityDescription(
            key=SensorKey.SMART_GRID_DHW_INCREASE,
            luxtronik_key=LP.P1122_SMART_GRID_DHW_INCREASE,
            device_key=DeviceKey.energy_management,
            **kwargs,
        )

    @staticmethod
    def _coordinator(*, dhw: bool) -> LuxtronikCoordinator:
        # 75.0 is the unwired-DHW-sensor reading of a heating-only unit.
        return make_coordinator(
            calculations={
                "ID_WEB_Zaehler_BetrZeitBW": 100 if dhw else 0,
                "ID_WEB_Temperatur_TBW": 48.0 if dhw else 75.0,
            },
            parameters={"SMART_GRID_DHW_INCREASE": 2.0},
        )

    def test_gated_entity_needs_the_gate_device(self):
        description = self._description(device_gate=DeviceKey.domestic_water)
        assert self._coordinator(dhw=True).entity_active(description) is True
        assert self._coordinator(dhw=False).entity_active(description) is False

    def test_no_gate_by_default(self):
        description = self._description()
        assert description.device_gate is None
        assert self._coordinator(dhw=False).entity_active(description) is True


class TestDeclaredActiveGates:
    """Gates declared on the predefined descriptions through
    `entity_active`, exercised on the real descriptions so a test fails
    if the declaration is dropped, not only if the coordinator breaks.
    """

    # region Room thermostat - P0033, not V0122
    # V0122 is the menu entry, not the device: it reads 1 on every unit in the
    # diagnostics corpus, including the 24 with P0033 = 0 whose room-
    # thermostat registers then sit at 0.0 forever. P0033 decides.
    ROOM_THERMOSTAT = (
        (SENSORS, SensorKey.ROOM_THERMOSTAT_TEMPERATURE),
        (SENSORS, SensorKey.ROOM_THERMOSTAT_TEMPERATURE_TARGET),
        (NUMBER_SENSORS, SensorKey.HEATING_ROOM_TEMPERATURE_IMPACT_FACTOR),
    )

    @staticmethod
    def _room_thermostat_coord(p0033: Any) -> LuxtronikCoordinator:
        return make_coordinator(
            visibilities={"ID_Visi_SysEin_Raumstation": 1},
            parameters={
                "ID_RBE_Einflussfaktor_RT_akt": 100,
                "ID_Einst_RFVEinb_akt": p0033,
            },
            calculations={"ID_WEB_RBE_RT_Ist": 21.0, "ID_WEB_RBE_RT_Soll": 21.5},
        )

    def _room_thermostat_active(self, p0033: Any) -> list[bool]:
        coord = self._room_thermostat_coord(p0033)
        return [
            gating.entity_active(coord, next(d for d in group if d.key == key))
            for group, key in self.ROOM_THERMOSTAT
        ]

    def test_room_thermostat_entities_not_created_without_thermostat(self):
        assert self._room_thermostat_active(0) == [False, False, False]

    def test_room_thermostat_entities_created_with_thermostat(self):
        assert self._room_thermostat_active(4) == [True, True, True]

    def test_room_thermostat_unknown_type_counts_as_present(self):
        """A code the enum does not know is still a fitted thermostat."""
        assert self._room_thermostat_active(99) == [True, True, True]

    # endregion Room thermostat
    # region Mixing-circuit cooling targets

    @staticmethod
    def _mk1_cooling_active(mk1_type: Any) -> bool:
        coord = make_coordinator(
            parameters={
                "ID_Einst_MK1Typ_akt": mk1_type,
                "ID_Sollwert_KuCft1_akt": 20.0,
            },
        )
        return gating.entity_active(
            coord, _number(SensorKey.COOLING_TARGET_TEMPERATURE_MK1)
        )

    def test_mixing_circuit_cooling(self):
        assert self._mk1_cooling_active(3) is True

    def test_mixing_circuit_heating_cooling(self):
        assert self._mk1_cooling_active(4) is True

    def test_mixing_circuit_not_cooling(self):
        assert self._mk1_cooling_active(0) is False
        assert self._mk1_cooling_active(2) is False

    def test_mixing_circuit_cooling_as_a_decoded_name(self):
        """The type register may gain a datatype and decode to a name. A
        formula that only knew the codes would quietly evaluate False and take
        the cooling targets away from every affected user, with nothing in
        the log - worse than the crash of #773.
        """
        assert self._mk1_cooling_active("cooling") is True
        assert self._mk1_cooling_active("heating_cooling") is True

    def test_every_mixing_circuit_declares_its_own_type(self):
        for key, type_register in (
            (SensorKey.COOLING_TARGET_TEMPERATURE_MK1, LP.P0042_MIXING_CIRCUIT1_TYPE),
            (SensorKey.COOLING_TARGET_TEMPERATURE_MK2, LP.P0130_MIXING_CIRCUIT2_TYPE),
            (SensorKey.COOLING_TARGET_TEMPERATURE_MK3, LP.P0780_MIXING_CIRCUIT3_TYPE),
        ):
            assert [c[0] for c in _number(key).exists_when] == [type_register], key

    # endregion Mixing-circuit cooling targets
    # region Mixing circuits - P0042 / P0130 / P0780, not V0007 / V0008 / V0211
    # ID_Visi_MK2 reads 1 on all 39 corpus units, yet only 2 of them heat on
    # MK2. The installer's circuit type decides: 0 none, 1 discharge, 2 load,
    # 3 cooling, 4 heating+cooling. An unconfigured circuit's flow sensor reads
    # 75.0 (open) or 0.0 in every corpus dump; a cooling-only one reads real
    # temperatures, so it keeps its flow sensors but not the heating curve.

    MK_TYPES = ("ID_Einst_MK1Typ_akt", "ID_Einst_MK2Typ_akt", "ID_Einst_MK3Typ_akt")
    MK_HEATING = {
        1: (
            (NUMBER_SENSORS, SensorKey.HEATING_CURVE_CIRCUIT1_END_TEMPERATURE),
            (
                NUMBER_SENSORS,
                SensorKey.HEATING_CURVE_CIRCUIT1_PARALLEL_SHIFT_TEMPERATURE,
            ),
            (NUMBER_SENSORS, SensorKey.HEATING_CURVE_CIRCUIT1_NIGHT_TEMPERATURE),
            (SELECT_ENTITIES, SensorKey.HEATING_MODE_MK1),
        ),
        2: (
            (NUMBER_SENSORS, SensorKey.HEATING_CURVE_CIRCUIT2_END_TEMPERATURE),
            (
                NUMBER_SENSORS,
                SensorKey.HEATING_CURVE_CIRCUIT2_PARALLEL_SHIFT_TEMPERATURE,
            ),
            (NUMBER_SENSORS, SensorKey.HEATING_CURVE_CIRCUIT2_NIGHT_TEMPERATURE),
            (SELECT_ENTITIES, SensorKey.HEATING_MODE_MK2),
        ),
        3: (
            (NUMBER_SENSORS, SensorKey.HEATING_CURVE_CIRCUIT3_END_TEMPERATURE),
            (
                NUMBER_SENSORS,
                SensorKey.HEATING_CURVE_CIRCUIT3_PARALLEL_SHIFT_TEMPERATURE,
            ),
            (NUMBER_SENSORS, SensorKey.HEATING_CURVE_CIRCUIT3_NIGHT_TEMPERATURE),
            (SELECT_ENTITIES, SensorKey.HEATING_MODE_MK3),
        ),
    }
    MK_FLOW = {
        1: (
            (SENSORS, SensorKey.FLOW_IN_CIRCUIT1_TEMPERATURE),
            (SENSORS, SensorKey.FLOW_IN_CIRCUIT1_TARGET_TEMPERATURE),
        ),
        2: (
            (SENSORS, SensorKey.FLOW_IN_CIRCUIT2_TEMPERATURE),
            (SENSORS, SensorKey.FLOW_IN_CIRCUIT2_TARGET_TEMPERATURE),
        ),
        3: (
            (SENSORS, SensorKey.FLOW_IN_CIRCUIT3_TEMPERATURE),
            (SENSORS, SensorKey.FLOW_IN_CIRCUIT3_TARGET_TEMPERATURE),
        ),
    }

    @classmethod
    def _mk_coord(cls, types: tuple[Any, Any, Any]) -> LuxtronikCoordinator:
        return make_coordinator(
            visibilities={"ID_Visi_MK1": 0, "ID_Visi_MK2": 0, "ID_Visi_MK3": 0},
            parameters={
                **dict(zip(cls.MK_TYPES, types, strict=True)),
                **{
                    f"ID_Einst_HzMK{n}{part}_akt": 30.0
                    for n in (1, 2, 3)
                    for part in ("E", "ANH", "ABS")
                },
                **{f"ID_Ba_Hz_MK{n}_akt": 0 for n in (1, 2, 3)},
            },
            calculations={
                **{f"ID_WEB_Temperatur_TFB{n}": 25.0 for n in (1, 2, 3)},
                **{f"ID_WEB_Sollwert_TVL_MK{n}": 30.0 for n in (1, 2, 3)},
            },
        )

    @staticmethod
    def _active(coord: LuxtronikCoordinator, entities) -> list[bool]:
        return [
            gating.entity_active(coord, next(d for d in group if d.key == key))
            for group, key in entities
        ]

    def test_heating_circuit_keeps_curve_mode_and_flow_sensors(self):
        for circuit_type in (1, 2, 4, "discharge", "load", "heating_cooling"):
            coord = self._mk_coord((circuit_type, 0, 0))
            assert self._active(coord, self.MK_HEATING[1]) == [True] * 4, circuit_type
            assert self._active(coord, self.MK_FLOW[1]) == [True] * 2, circuit_type

    def test_cooling_circuit_keeps_only_its_flow_sensors(self):
        for circuit_type in (3, "cooling"):
            coord = self._mk_coord((circuit_type, 0, 0))
            assert self._active(coord, self.MK_HEATING[1]) == [False] * 4, circuit_type
            assert self._active(coord, self.MK_FLOW[1]) == [True] * 2, circuit_type

    def test_unconfigured_circuit_creates_nothing(self):
        for circuit_type in (0, "off"):
            coord = self._mk_coord((circuit_type, 0, 0))
            assert self._active(coord, self.MK_HEATING[1]) == [False] * 4, circuit_type
            assert self._active(coord, self.MK_FLOW[1]) == [False] * 2, circuit_type

    def test_each_circuit_follows_its_own_type(self):
        """Guzz-T's MSW 12 (#292): MK1 unused, MK2 and MK3 discharge."""
        coord = self._mk_coord((0, 1, 3))
        assert self._active(coord, self.MK_HEATING[1] + self.MK_FLOW[1]) == [False] * 6
        assert self._active(coord, self.MK_HEATING[2] + self.MK_FLOW[2]) == [True] * 6
        assert self._active(coord, self.MK_HEATING[3]) == [False] * 4
        assert self._active(coord, self.MK_FLOW[3]) == [True] * 2

    def test_existing_circuit_entities_start_enabled(self):
        """Existence says the circuit is configured, so its entities start
        enabled."""
        for circuit in (1, 2, 3):
            for group, key in self.MK_HEATING[circuit] + self.MK_FLOW[circuit]:
                description = next(d for d in group if d.key == key)
                assert description.entity_registry_enabled_default is not False, key

    # endregion Mixing circuits
    # region Smart Grid offsets - P1030

    SMART_GRID_OFFSETS = (
        SensorKey.SMART_GRID_HEATING_REDUCTION,
        SensorKey.SMART_GRID_HEATING_INCREASE,
        SensorKey.SMART_GRID_DHW_INCREASE,
    )

    @staticmethod
    def _smart_grid_coord(smart_grid: Any, *, dhw: bool = True) -> LuxtronikCoordinator:
        return make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Zaehler_BetrZeitHz": 100,
                "ID_WEB_Zaehler_BetrZeitBW": 100 if dhw else 0,
            },
            parameters={
                "ID_Einst_SmartGrid": smart_grid,
                "SMART_GRID_HEATING_REDUCTION": -2.0,
                "SMART_GRID_HEATING_INCREASE": 2.0,
                "SMART_GRID_DHW_INCREASE": 2.0,
            },
        )

    def _smart_grid_active(self, coord: LuxtronikCoordinator) -> list[bool]:
        return [
            gating.entity_active(coord, _number(key)) for key in self.SMART_GRID_OFFSETS
        ]

    def test_smart_grid_offsets_not_created_when_switched_off(self):
        """P1030 off means the Smart Grid submenu does not exist on the
        controller either (#765). 25 of the 29 pumps in the corpus are here.
        The SmartGridMode datatype decodes it, so off reads "off".
        """
        coord = self._smart_grid_coord("off")
        assert self._smart_grid_active(coord) == [False, False, False]

    def test_smart_grid_offsets_created_when_switched_on(self):
        for mode in ("plus_minus", "sg_1_0", "sg_1_1"):
            coord = self._smart_grid_coord(mode)
            assert self._smart_grid_active(coord) == [True, True, True], mode

    def test_smart_grid_offsets_created_for_an_unknown_mode(self):
        """An undocumented code passes the SmartGridMode datatype through as
        an int. smart_grid_enabled counts that as on, and so must the gate.
        """
        coord = self._smart_grid_coord(5)
        assert self._smart_grid_active(coord) == [True, True, True]

    def test_smart_grid_dhw_offset_needs_a_dhw_circuit(self):
        """The declared gate must not overrule the device gate."""
        coord = self._smart_grid_coord("plus_minus", dhw=False)
        assert self._smart_grid_active(coord) == [True, True, False]

    # endregion Smart Grid offsets


# ===========================================================================
# firmware_incompatible
# ===========================================================================


class TestIsVersionNotCompatible:
    def test_no_constraints(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        desc = LuxtronikEntityDescription(key="test")
        assert gating.firmware_incompatible(coord, desc) is False

    def test_min_minor_version_met(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        desc = LuxtronikEntityDescription(
            key="test", min_firmware_version_minor=Version("80.0")
        )
        assert gating.firmware_incompatible(coord, desc) is False

    def test_min_minor_version_not_met(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        desc = LuxtronikEntityDescription(
            key="test", min_firmware_version_minor=Version("91.0")
        )
        assert gating.firmware_incompatible(coord, desc) is True

    def test_max_minor_version_exceeded(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        desc = LuxtronikEntityDescription(
            key="test", max_firmware_version_minor=Version("89.0")
        )
        assert gating.firmware_incompatible(coord, desc) is True

    @pytest.mark.parametrize(
        ("firmware", "incompatible"),
        [
            ("V3.92.3", False),
            ("V3.81", False),
            ("V2.88.3", True),
            ("V1.90.0", True),
            ("V4.81.3", True),
            # Unparsable firmware reads as series 0, which is no listed series.
            ("garbage", True),
        ],
    )
    def test_firmware_series(self, firmware, incompatible):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": firmware})
        desc = LuxtronikEntityDescription(key="test", firmware_series=(3,))
        assert gating.firmware_incompatible(coord, desc) is incompatible
