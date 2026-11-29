"""Tests for custom_components.luxtronik2.water_heater constants and mappings."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.water_heater import (
    STATE_ELECTRIC,
    STATE_HEAT_PUMP,
    STATE_PERFORMANCE,
)
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TIMEOUT, STATE_OFF
import pytest

from conftest import make_coordinator_data
from custom_components.luxtronik2.const import (
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    DeviceKey,
    LuxMode,
    LuxOperationMode,
)
from custom_components.luxtronik2.water_heater import (
    OPERATION_MAPPING,
    WATER_HEATERS,
)


class TestOperationMapping:
    def test_off(self):
        assert OPERATION_MAPPING[LuxMode.off] == STATE_OFF

    def test_automatic(self):
        assert OPERATION_MAPPING[LuxMode.automatic] == STATE_HEAT_PUMP

    def test_second_heatsource(self):
        assert OPERATION_MAPPING[LuxMode.second_heatsource] == STATE_ELECTRIC

    def test_party(self):
        assert OPERATION_MAPPING[LuxMode.party] == STATE_PERFORMANCE

    def test_holidays(self):
        assert OPERATION_MAPPING[LuxMode.holidays] == STATE_HEAT_PUMP


class TestWaterHeaterDescriptions:
    def test_water_heaters_count(self):
        assert len(WATER_HEATERS) == 2  # old firmware + new firmware

    def test_all_domestic_water(self):
        for wh in WATER_HEATERS:
            assert wh.device_key == DeviceKey.domestic_water
            assert wh.luxtronik_action_heating == LuxOperationMode.domestic_water

    def test_firmware_version_split(self):
        """First WH is for firmware < 88.3, second for >= 88.3."""
        from packaging.version import Version

        old = WATER_HEATERS[0]
        new = WATER_HEATERS[1]
        assert old.max_firmware_version_minor == Version("88.2")
        assert new.min_firmware_version_minor == Version("88.3")


# ===========================================================================
# Helpers for water heater entity tests
# ===========================================================================

_ENTRY_DATA = {
    CONF_HOST: "192.168.1.100",
    CONF_PORT: DEFAULT_PORT,
    CONF_TIMEOUT: DEFAULT_TIMEOUT,
    CONF_MAX_DATA_LENGTH: DEFAULT_MAX_DATA_LENGTH,
    CONF_HA_SENSOR_PREFIX: DOMAIN,
}


def _mock_entry():
    entry = MagicMock()
    entry.data = _ENTRY_DATA.copy()
    entry.options = {}
    return entry


def _mock_coordinator(data=None):
    if data is None:
        data = make_coordinator_data()
    coord = MagicMock()
    coord.data = data
    coord.entity_active.return_value = True
    coord.entity_visible.return_value = True
    coord.get_device.return_value = MagicMock()
    coord.last_update_success = True
    return coord


def _patch_entity(entity):
    entity.hass = MagicMock()
    entity.hass.config.time_zone = "UTC"
    entity.async_write_ha_state = MagicMock()
    entity.async_schedule_update_ha_state = MagicMock()


# ===========================================================================
# water_heater.py — unavailable_keys log (line 115)
# ===========================================================================


class TestWaterHeaterUnavailableKeys:
    @pytest.mark.asyncio
    async def test_unavailable_keys_logged(self):
        from custom_components.luxtronik2.water_heater import async_setup_entry

        coord = _mock_coordinator(make_coordinator_data())
        entry = MagicMock()
        entry.runtime_data = coord

        added = []
        with (
            patch(
                "custom_components.luxtronik2.water_heater.key_exists",
                return_value=False,
            ),
            patch("custom_components.luxtronik2.water_heater.LOGGER") as mock_logger,
        ):
            await async_setup_entry(
                MagicMock(), entry, lambda entities: added.extend(entities)
            )
            mock_logger.debug.assert_called()


# ===========================================================================
# water_heater.py — max_temp and the set_temperature range guard
# ===========================================================================


def _water_heater(parameters):
    from custom_components.luxtronik2.water_heater import LuxtronikWaterHeater

    coord = _mock_coordinator(make_coordinator_data(parameters=parameters))
    coord.async_write = AsyncMock(return_value=coord.data)
    entity = LuxtronikWaterHeater(MagicMock(), _mock_entry(), coord, WATER_HEATERS[0])
    _patch_entity(entity)
    return entity, coord


class TestWaterHeaterMaxTemp:
    def test_max_temp_from_data(self):
        entity, _ = _water_heater({"ID_Einst_BW_max": 65.0})
        assert entity.max_temp == 65.0

    def test_low_but_valid_max_temp_is_kept(self):
        # A V1.90 LWC 407 in the corpus is configured to 46 °C.
        entity, _ = _water_heater({"ID_Einst_BW_max": 46.0})
        assert entity.max_temp == 46.0

    def test_max_temp_zero_falls_back(self):
        # #900: B1.52 reads P0973 as 0; the card then clamped +/- to 0 °C.
        entity, _ = _water_heater({"ID_Einst_BW_max": 0.0})
        assert entity.max_temp == 65.0

    def test_max_temp_at_min_temp_falls_back(self):
        entity, _ = _water_heater({"ID_Einst_BW_max": 30.0})
        assert entity.max_temp == 65.0

    def test_max_temp_fallback_on_missing_key(self):
        entity, _ = _water_heater({})
        assert entity.max_temp == 65.0

    def test_max_temp_fallback_on_conversion_error(self):
        entity, _ = _water_heater({"ID_Einst_BW_max": "not_a_number"})
        assert entity.max_temp == 65.0


class TestWaterHeaterSetTemperatureRange:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("temperature", [0.0, 29.5, 65.5])
    async def test_out_of_range_is_rejected_before_any_write(self, temperature):
        from homeassistant.exceptions import ServiceValidationError

        entity, coord = _water_heater({"ID_Einst_BW_max": 0.0})
        with pytest.raises(ServiceValidationError) as err:
            await entity.async_set_temperature(temperature=temperature)
        assert err.value.translation_key == "temperature_out_of_range"
        await entity._async_write_temperature()  # what the debouncer would call
        coord.async_write.assert_not_called()

    @pytest.mark.asyncio
    async def test_rejected_call_keeps_the_queued_value(self):
        from homeassistant.exceptions import ServiceValidationError

        entity, coord = _water_heater({"ID_Einst_BW_max": 0.0})
        await entity.async_set_temperature(temperature=50.0)
        with pytest.raises(ServiceValidationError):
            await entity.async_set_temperature(temperature=0.0)
        await entity._async_write_temperature()
        coord.async_write.assert_called_once_with("ID_Einst_BWS_akt", 50.0)

    @pytest.mark.asyncio
    async def test_error_shows_rounded_values(self):
        from homeassistant.exceptions import ServiceValidationError

        entity, _ = _water_heater({"ID_Einst_BW_max": 0.0})
        with pytest.raises(ServiceValidationError) as err:
            await entity.async_set_temperature(temperature=71.11111111111111)
        assert err.value.translation_placeholders == {
            "temperature": "71.1",
            "min_temp": "30",
            "max_temp": "65",
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("temperature", [30.0, 52.5, 65.0])
    async def test_in_range_is_written(self, temperature):
        entity, coord = _water_heater({"ID_Einst_BW_max": 0.0})
        await entity.async_set_temperature(temperature=temperature)
        await entity._async_write_temperature()
        coord.async_write.assert_called_once_with("ID_Einst_BWS_akt", temperature)
