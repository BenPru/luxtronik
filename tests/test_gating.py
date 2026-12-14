"""Tests for gating: whether an entity or device exists on this heat pump."""

from __future__ import annotations

import pytest

from conftest import make_coordinator, make_coordinator_data
from custom_components.luxtronik2 import gating
from custom_components.luxtronik2.const import DeviceKey, LuxMkTypes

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
