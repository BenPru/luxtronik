"""Tests for custom_components.luxtronik2.base (LuxtronikEntity)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_TIMEOUT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTime,
)
import pytest

from conftest import make_coordinator_data
from custom_components.luxtronik2.base import (
    LuxtronikEntity,
    active_descriptions,
    entity_blocks,
    entity_exists,
)
from custom_components.luxtronik2.const import (
    CONF_DISABLED_ENTITY_GROUPS,
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    PARSED_COUNT_ATTR,
    DeviceKey,
    EntityGroup,
    LuxCalculation as LC,
    LuxMode,
    LuxOperationMode,
    LuxParameter as LP,
    SensorAttrFormat,
    SensorAttrKey as SA,
    SensorKey,
)
from custom_components.luxtronik2.model import (
    LuxtronikClimateDescription,
    LuxtronikEntityAttributeDescription,
    LuxtronikIndexSensorDescription,
    LuxtronikSensorDescription,
    PresenceRequirement,
    RegisterPresence,
)
from custom_components.luxtronik2.sensor import LuxtronikSensorEntity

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
    return entry


def _mock_coordinator(data=None):
    if data is None:
        data = make_coordinator_data()
    coord = MagicMock()
    coord.data = data
    coord.entity_active.return_value = True
    coord.get_device.return_value = MagicMock()
    return coord


def _patch_entity(entity):
    entity.hass = MagicMock()
    entity.hass.config.time_zone = "UTC"
    entity.async_write_ha_state = MagicMock()
    entity.async_schedule_update_ha_state = MagicMock()


def _make_sensor_entity(data=None, description=None):
    hass = MagicMock()
    entry = _mock_entry()
    coord = _mock_coordinator(data)
    if description is None:
        description = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
    entity = LuxtronikSensorEntity(hass, entry, coord, description, DeviceKey.heatpump)
    _patch_entity(entity)
    return entity


# ===========================================================================
# _handle_coordinator_update (base)
# ===========================================================================


class TestBaseHandleCoordinatorUpdate:
    def test_datetime_without_tzinfo_gets_timezone(self):
        """Datetime values without tzinfo get local timezone."""
        naive_dt = datetime(2024, 1, 15, 10, 30, 0)
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": naive_dt})
        entity = _make_sensor_entity(data)
        # Call the base _handle_coordinator_update
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert entity._attr_state.tzinfo is not None

    def test_icon_by_state(self):
        """Icon changes based on state."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": "heating"})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            icon="mdi:default",
            icon_by_state={"heating": "mdi:fire"},
        )
        entity = _make_sensor_entity(data, desc)
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert entity._attr_icon == "mdi:fire"

    def test_icon_fallback(self):
        """When no matching icon_by_state, use default icon."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": "unknown"})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            icon="mdi:default",
            icon_by_state={"heating": "mdi:fire"},
        )
        entity = _make_sensor_entity(data, desc)
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert entity._attr_icon == "mdi:default"


# ===========================================================================
# compute_is_on
# ===========================================================================


class TestComputeIsOn:
    def _make_entity_with_on_state(
        self, on_state, state=None, inverted=False, on_states=None
    ):
        from custom_components.luxtronik2.model import LuxtronikSwitchDescription

        desc = LuxtronikSwitchDescription(
            key=SensorKey.HEATING,
            luxtronik_key=LP.P0003_MODE_HEATING,
            device_key=DeviceKey.heating,
            on_state=on_state,
            inverted=inverted,
            on_states=on_states,
        )
        from custom_components.luxtronik2.switch import LuxtronikSwitchEntity

        hass = MagicMock()
        entry = _mock_entry()
        coord = _mock_coordinator()
        entity = LuxtronikSwitchEntity(hass, entry, coord, desc, DeviceKey.heating)
        return entity

    def test_bool_on_state_true(self):
        entity = self._make_entity_with_on_state(True)
        assert entity.compute_is_on(True) is True

    def test_bool_on_state_false(self):
        entity = self._make_entity_with_on_state(True)
        assert entity.compute_is_on(False) is False

    def test_string_state_matches(self):
        entity = self._make_entity_with_on_state("active")
        assert entity.compute_is_on("active") is True

    def test_string_state_not_matches(self):
        entity = self._make_entity_with_on_state("active")
        assert entity.compute_is_on("inactive") is False

    def test_on_states_list(self):
        entity = self._make_entity_with_on_state(
            "active", on_states=["active", "running"]
        )
        assert entity.compute_is_on("running") is True

    def test_inverted(self):
        entity = self._make_entity_with_on_state(True, inverted=True)
        assert entity.compute_is_on(True) is False
        assert entity.compute_is_on(False) is True

    def test_none_state_with_bool_on_state(self):
        entity = self._make_entity_with_on_state(True)
        assert entity.compute_is_on(None) is False

    def test_int_state_as_bool(self):
        entity = self._make_entity_with_on_state(True)
        assert entity.compute_is_on(1) is True
        assert entity.compute_is_on(0) is False


# ===========================================================================
# formatted_data
# ===========================================================================


class TestFormattedData:
    def test_hour_minute_format(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 7200})
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.TIMER_HEATPUMP_ON,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.HOUR_MINUTE,
        )
        result = entity.formatted_data(attr)
        assert UnitOfTime.HOURS in result
        assert "2:00" in result

    def test_celsius_tenth_format(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 255})
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.TIMER_HEATPUMP_ON,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.CELSIUS_TENTH,
        )
        result = entity.formatted_data(attr)
        assert "25.5" in result

    def test_none_value_returns_empty(self):
        data = make_coordinator_data(calculations={})
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.TIMER_HEATPUMP_ON,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
        )
        result = entity.formatted_data(attr)
        assert result == ""

    def test_no_format_returns_str(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 42})
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.TIMER_HEATPUMP_ON,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
        )
        result = entity.formatted_data(attr)
        assert result == "42"

    def test_datetime_value_returns_str(self):
        dt = datetime(2024, 1, 15, 10, 30, 0)
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": dt})
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.TIMER_HEATPUMP_ON,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.HOUR_MINUTE,
        )
        # datetime is handled before format check
        result = entity.formatted_data(attr)
        assert "2024" in result

    def test_switch_gap_heating(self):
        """Test SWITCH_GAP format when heating."""
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_HRHyst_akt": 50,  # 50 * 0.1 = 5.0
            },
            calculations={
                "ID_WEB_Temperatur_TRL": 30.0,  # flow_out
                "ID_WEB_Sollwert_TRL_HZ": 28.0,  # flow_out_target
                "ID_WEB_WP_BZ_akt": LuxOperationMode.heating,
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.SWITCH_GAP,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.SWITCH_GAP,
        )
        result = entity.formatted_data(attr)
        assert "K" in result  # UnitOfTemperature.KELVIN

    def test_switch_gap_not_heating_not_off(self):
        """Test SWITCH_GAP when mode is not heating and not off."""
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",  # not LuxMode.off
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_HRHyst_akt": 50,
            },
            calculations={
                "ID_WEB_Temperatur_TRL": 30.0,
                "ID_WEB_Sollwert_TRL_HZ": 28.0,
                "ID_WEB_WP_BZ_akt": LuxOperationMode.domestic_water,
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.SWITCH_GAP,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.SWITCH_GAP,
        )
        result = entity.formatted_data(attr)
        assert "K" in result

    def test_switch_gap_mode_off(self):
        """Test SWITCH_GAP when heating mode is off."""
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": LuxMode.off,
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_HRHyst_akt": 50,
            },
            calculations={
                "ID_WEB_Temperatur_TRL": 30.0,
                "ID_WEB_Sollwert_TRL_HZ": 28.0,
                "ID_WEB_WP_BZ_akt": LuxOperationMode.domestic_water,
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        entity = _make_sensor_entity(data)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.SWITCH_GAP,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.SWITCH_GAP,
        )
        result = entity.formatted_data(attr)
        assert result == ""


# ===========================================================================
# async_added_to_hass
# ===========================================================================


class TestAsyncAddedToHass:
    @pytest.mark.asyncio
    async def test_restores_last_state(self):
        entity = _make_sensor_entity()
        last_state = MagicMock()
        last_state.state = "25.5"
        last_state.attributes = {}
        entity.async_get_last_state = AsyncMock(return_value=last_state)
        entity.async_get_last_extra_data = AsyncMock(return_value=None)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()
        # Prevent _handle_coordinator_update from overwriting
        entity.coordinator.data = None

        with patch("custom_components.luxtronik2.base.async_dispatcher_connect"):
            await LuxtronikEntity.async_added_to_hass(entity)

        assert entity._attr_state == "25.5"

    @pytest.mark.asyncio
    async def test_restores_attr_cache_on_startup(self):
        """When last_state has restorable attrs, they fill _attr_cache."""
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            extra_attributes=(
                LuxtronikEntityAttributeDescription(
                    key=SA.TIMER_HEATPUMP_ON,
                    luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
                    restore_on_startup=True,
                ),
                LuxtronikEntityAttributeDescription(
                    key=SA.LUXTRONIK_KEY,
                    luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
                    restore_on_startup=False,
                ),
            ),
        )
        entity = _make_sensor_entity(description=desc)
        last_state = MagicMock()
        last_state.state = "25.5"
        last_state.attributes = {SA.TIMER_HEATPUMP_ON: "restored_value"}
        entity.async_get_last_state = AsyncMock(return_value=last_state)
        entity.async_get_last_extra_data = AsyncMock(return_value=None)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()
        entity.coordinator.data = None

        with patch("custom_components.luxtronik2.base.async_dispatcher_connect"):
            await LuxtronikEntity.async_added_to_hass(entity)

        assert entity._attr_cache[SA.TIMER_HEATPUMP_ON] == "restored_value"

    @pytest.mark.asyncio
    async def test_no_last_state_still_runs_tail_setup(self):
        """First-ever add (no previous state) must still run the tail of the method:
        dispatcher hookup and the initial _handle_coordinator_update call."""
        entity = _make_sensor_entity()
        entity.async_get_last_state = AsyncMock(return_value=None)
        entity.async_get_last_extra_data = AsyncMock(return_value=None)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()

        with patch(
            "custom_components.luxtronik2.base.async_dispatcher_connect"
        ) as mock_connect:
            await LuxtronikEntity.async_added_to_hass(entity)

        mock_connect.assert_called_once()
        # coordinator.data is truthy (set in _mock_coordinator), so the initial
        # _handle_coordinator_update call must have run and written HA state.
        entity.async_write_ha_state.assert_called()

    @pytest.mark.asyncio
    async def test_unavailable_state_not_restored(self):
        """A previous state of STATE_UNAVAILABLE must not overwrite _attr_state."""
        entity = _make_sensor_entity()
        freshly_computed_state = entity._attr_state
        last_state = MagicMock()
        last_state.state = STATE_UNAVAILABLE
        last_state.attributes = {}
        entity.async_get_last_state = AsyncMock(return_value=last_state)
        entity.async_get_last_extra_data = AsyncMock(return_value=None)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()
        entity.coordinator.data = None

        with patch("custom_components.luxtronik2.base.async_dispatcher_connect"):
            await LuxtronikEntity.async_added_to_hass(entity)

        assert entity._attr_state == freshly_computed_state
        assert entity._attr_state != STATE_UNAVAILABLE

    @pytest.mark.asyncio
    async def test_unknown_state_not_restored(self):
        """A previous state of STATE_UNKNOWN must not overwrite _attr_state."""
        entity = _make_sensor_entity()
        freshly_computed_state = entity._attr_state
        last_state = MagicMock()
        last_state.state = STATE_UNKNOWN
        last_state.attributes = {}
        entity.async_get_last_state = AsyncMock(return_value=last_state)
        entity.async_get_last_extra_data = AsyncMock(return_value=None)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()
        entity.coordinator.data = None

        with patch("custom_components.luxtronik2.base.async_dispatcher_connect"):
            await LuxtronikEntity.async_added_to_hass(entity)

        assert entity._attr_state == freshly_computed_state
        assert entity._attr_state != STATE_UNKNOWN

    @pytest.mark.asyncio
    async def test_restores_extra_data(self):
        entity = _make_sensor_entity()
        last_state = MagicMock()
        last_state.state = "42"
        last_state.attributes = {}
        entity.async_get_last_state = AsyncMock(return_value=last_state)

        extra_data = MagicMock()
        extra_data.as_dict.return_value = {"_restored_value": 22.0}
        entity.async_get_last_extra_data = AsyncMock(return_value=extra_data)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()

        with patch("custom_components.luxtronik2.base.async_dispatcher_connect"):
            await LuxtronikEntity.async_added_to_hass(entity)

        assert entity._restored_value == 22.0

    @pytest.mark.asyncio
    async def test_restore_renames_map_stored_keys(self):
        entity = _make_sensor_entity()
        entity._restore_renames = {"_stored_key": "_entity_attr"}
        entity.async_get_last_state = AsyncMock(return_value=None)
        extra_data = MagicMock()
        extra_data.as_dict.return_value = {"_stored_key": 1.5, "_kept": 2}
        entity.async_get_last_extra_data = AsyncMock(return_value=extra_data)
        entity.async_on_remove = MagicMock()
        entity.entity_id = "sensor.test_entity"
        entity.platform = MagicMock()

        with patch("custom_components.luxtronik2.base.async_dispatcher_connect"):
            await LuxtronikEntity.async_added_to_hass(entity)

        assert entity._entity_attr == 1.5
        assert entity._kept == 2
        assert not hasattr(entity, "_stored_key")

    @pytest.mark.asyncio
    async def test_exception_is_caught(self):
        entity = _make_sensor_entity()
        entity.async_get_last_state = AsyncMock(side_effect=Exception("test error"))
        entity.platform = MagicMock()

        # Should not raise
        await LuxtronikEntity.async_added_to_hass(entity)


# ===========================================================================
# _handle_coordinator_update — icon with current_operation
# ===========================================================================


class TestIconByState:
    def test_icon_by_state_sets_icon(self):
        """When icon_by_state matches current state, _attr_icon is set."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 25.0})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            icon="mdi:water",
            icon_by_state={25.0: "mdi:water-check"},
        )
        entity = _make_sensor_entity(data, desc)
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert entity._attr_icon == "mdi:water-check"

    def test_icon_by_state_fallback_to_icon(self):
        """When icon_by_state doesn't match, falls back to descr.icon."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 99.0})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            icon="mdi:water",
            icon_by_state={25.0: "mdi:water-check"},
        )
        entity = _make_sensor_entity(data, desc)
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert entity._attr_icon == "mdi:water"

    def test_icon_by_state_clears_stale_icon(self):
        """When icon_by_state doesn't match and descr.icon is None, stale icon is cleared."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 99.0})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            icon_by_state={25.0: "mdi:water-check"},
        )
        entity = _make_sensor_entity(data, desc)
        entity._attr_icon = "mdi:water-check"  # simulate previous match
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert entity._attr_icon is None

    def test_no_icon_set_without_icon_by_state(self):
        """When icon_by_state is not set, _attr_icon is not touched (icons.json handles it)."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 25.0})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        entity = _make_sensor_entity(data, desc)
        LuxtronikEntity._handle_coordinator_update(entity, data)
        assert not hasattr(entity, "_attr_icon") or entity._attr_icon is None


# ===========================================================================
# entity_registry_enabled_default comes from the description alone
# ===========================================================================


class TestBaseEntityRegistryEnabledDefault:
    """No visibility flag adjusts it any more (corpus, 2026-12)."""

    def _default(self, **kwargs) -> bool:
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            **kwargs,
        )
        entity = LuxtronikSensorEntity(
            MagicMock(), _mock_entry(), _mock_coordinator(), desc, DeviceKey.heatpump
        )
        _patch_entity(entity)
        return entity.entity_description.entity_registry_enabled_default

    def test_omitted_default_is_enabled(self):
        assert self._default() is True

    def test_explicit_false_is_kept(self):
        assert self._default(entity_registry_enabled_default=False) is False


# ===========================================================================
# StrEnum / None / else branches in __init__ loop (base.py lines 103, 109)
# ===========================================================================


class TestBaseExtraKeyLoop:
    def test_strenum_value_in_extra_attrs(self):
        """StrEnum value is formatted as 'name[1:5] value'."""
        desc = LuxtronikClimateDescription(
            key=SensorKey.HEATING,
            luxtronik_key=LP.P0003_MODE_HEATING,
            device_key=DeviceKey.heating,
            luxtronik_key_current_temperature=LC.C0227_ROOM_THERMOSTAT_TEMPERATURE,
            luxtronik_key_current_action=LC.C0080_STATUS,
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heating)
        _patch_entity(entity)
        assert (
            "luxtronik_key_current_temperature" in entity._attr_extra_state_attributes
        )
        val = entity._attr_extra_state_attributes["luxtronik_key_current_temperature"]
        assert isinstance(val, str)
        assert LC.C0227_ROOM_THERMOSTAT_TEMPERATURE.value in val

    def test_non_strenum_value_in_extra_attrs(self):
        """Non-StrEnum value is stored directly."""
        desc = LuxtronikClimateDescription(
            key=SensorKey.HEATING,
            luxtronik_key=LP.P0003_MODE_HEATING,
            device_key=DeviceKey.heating,
            luxtronik_key_current_temperature="sensor.my_temp",  # string, not StrEnum
            luxtronik_key_current_action=LC.C0080_STATUS,
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heating)
        _patch_entity(entity)
        assert (
            entity._attr_extra_state_attributes["luxtronik_key_current_temperature"]
            == "sensor.my_temp"
        )

    def test_none_value_skipped_in_extra_attrs(self):
        """When a luxtronik_key_* field is None, it's skipped."""
        desc = LuxtronikIndexSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            luxtronik_key_timestamp=None,  # pyright: ignore[reportArgumentType]
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heatpump)
        _patch_entity(entity)
        assert "luxtronik_key_timestamp" not in entity._attr_extra_state_attributes


# ===========================================================================
# _restore_attr_value (base.py line 162), _data_update (base.py line 171)
# ===========================================================================


class TestBaseHelperMethods:
    def test_restore_attr_value_passthrough(self):
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heatpump)
        _patch_entity(entity)
        assert entity._restore_attr_value(42) == 42
        assert entity._restore_attr_value(None) is None

    @pytest.mark.asyncio
    async def test_data_update_calls_handle(self):
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heatpump)
        _patch_entity(entity)
        with patch.object(entity, "_handle_coordinator_update") as mock_handle:
            await entity._data_update(MagicMock())
            mock_handle.assert_called_once()


# ===========================================================================
# _enrich_extra_attributes (base.py lines 227-231)
# ===========================================================================


class TestBaseEnrichExtraAttributes:
    def test_skips_attr_with_no_format_and_unset_key(self):
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            extra_attributes=(
                LuxtronikEntityAttributeDescription(
                    key=SA.TIMER_HEATPUMP_ON,
                    luxtronik_key=LP.UNSET,
                    format=None,
                ),
            ),
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heatpump)
        _patch_entity(entity)
        entity._enrich_extra_attributes()
        assert SA.TIMER_HEATPUMP_ON.value not in entity._attr_extra_state_attributes

    def test_includes_attr_with_format(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 7200})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            extra_attributes=(
                LuxtronikEntityAttributeDescription(
                    key=SA.TIMER_HEATPUMP_ON,
                    luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
                    format=SensorAttrFormat.HOUR_MINUTE,
                ),
            ),
        )
        coord = _mock_coordinator(data)
        entity = LuxtronikSensorEntity(
            MagicMock(), _mock_entry(), coord, desc, DeviceKey.heatpump
        )
        _patch_entity(entity)
        entity._enrich_extra_attributes()
        assert SA.TIMER_HEATPUMP_ON.value in entity._attr_extra_state_attributes


# ===========================================================================
# _schedule_immediate_update (base.py line 239)
# ===========================================================================


class TestBaseScheduleImmediateUpdate:
    def test_schedule_immediate_update(self):
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        coord = _mock_coordinator()
        entity = LuxtronikEntity(coord, desc, DeviceKey.heatpump)
        _patch_entity(entity)
        entity._schedule_immediate_update()
        entity.async_schedule_update_ha_state.assert_called_once_with(True)


# ===========================================================================
# return str(value) fallback (base.py line 274)
# ===========================================================================


class TestBaseFormattedDataFallback:
    def test_unknown_format_returns_str(self):
        """When format doesn't match any known case, return str(value)."""
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 42})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        coord = _mock_coordinator(data)
        entity = LuxtronikSensorEntity(
            MagicMock(), _mock_entry(), coord, desc, DeviceKey.heatpump
        )
        _patch_entity(entity)
        attr = LuxtronikEntityAttributeDescription(
            key=SA.TIMER_HEATPUMP_ON,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            format=SensorAttrFormat.TIMESTAMP_LAST_OVER,
        )
        result = entity.formatted_data(attr)
        assert result == "42"


# ===========================================================================
# luxtronik_key attributes for entities without a register
# ===========================================================================


class TestLuxtronikKeyAttribute:
    """UNSET means "no register", so there is nothing to point at.

    The attribute used to read "NSET UNSET" - the enum name sliced as if it
    were a P/C index - on the SmartGrid status sensor and the manual EVU2
    switch (#500).
    """

    def _attrs(self, description):
        entity = LuxtronikEntity(_mock_coordinator(), description, DeviceKey.heatpump)
        return entity._attr_extra_state_attributes

    @pytest.mark.parametrize("unset", [LP.UNSET, LC.UNSET])
    def test_no_luxtronik_key_attribute_without_a_register(self, unset):
        desc = LuxtronikSensorDescription(
            key=SensorKey.SMART_GRID_STATUS,
            luxtronik_key=unset,
            device_key=DeviceKey.heatpump,
        )
        assert SA.LUXTRONIK_KEY not in self._attrs(desc)

    def test_luxtronik_key_attribute_names_the_register(self):
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        assert self._attrs(desc)[SA.LUXTRONIK_KEY] == (
            f"0011 {LC.C0011_FLOW_OUT_TEMPERATURE.value}"
        )

    def test_unset_secondary_key_is_skipped(self):
        """`luxtronik_key_*` fields default to UNSET on every description."""
        desc = LuxtronikIndexSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
        assert "luxtronik_key_timestamp" not in self._attrs(desc)


# ===========================================================================
# entity_exists / active_descriptions
# ===========================================================================


def _name(key: LP | LC) -> str:
    """The library register name behind a "group.name" key."""
    return str(key).split(".", 1)[1]


def _exists_coordinator(
    parameters=None, calculations=None, calculations_parsed_count=None
):
    """A real coordinator, so `entity_active` and `get_value` run for real."""
    from conftest import make_coordinator

    coord = make_coordinator(parameters=parameters, calculations=calculations)
    if calculations_parsed_count is not None:
        setattr(coord.data.calculations, PARSED_COUNT_ATTR, calculations_parsed_count)
    return coord


def _requiring(*requirements: PresenceRequirement) -> LuxtronikSensorDescription:
    return LuxtronikSensorDescription(
        key=SensorKey.STATUS, required_registers=requirements
    )


class TestEntityExists:
    """`entity_exists` = `entity_active` plus the declared registers."""

    def test_defined_key_exists_but_undecoded_value_still_exists(self):
        """A returned selection whose code the tables do not know reads None;
        DEFINED still creates the entity, so the unknown-code warning can ask
        for a report instead of the entity silently missing.
        """
        coord = _exists_coordinator(
            parameters={_name(LP.P1030_SMART_GRID_SWITCH): None}
        )
        descr = LuxtronikSensorDescription(
            key=SensorKey.STATUS, luxtronik_key=LP.P1030_SMART_GRID_SWITCH
        )
        assert entity_exists(coord, descr) is True

    def test_returned_requires_a_value(self):
        coord = _exists_coordinator(
            parameters={_name(LP.P1030_SMART_GRID_SWITCH): None}
        )
        descr = _requiring(
            PresenceRequirement(
                (LP.P1030_SMART_GRID_SWITCH,), RegisterPresence.RETURNED
            )
        )
        assert entity_exists(coord, descr) is False

    def test_short_block_defined_yes_returned_no(self):
        """Below upstream's defined index `key_exists` cannot rule a register
        out (#765): the block ends before C0185 (one register returned), yet
        DEFINED says yes; RETURNED looks at the value the block did not hold.
        """
        coord = _exists_coordinator(
            calculations={_name(LC.C0031_EVU_UNLOCKED): 1, _name(LC.C0185_EVU2): None},
            calculations_parsed_count=1,
        )
        defined = _requiring(PresenceRequirement((LC.C0185_EVU2,)))
        returned = _requiring(
            PresenceRequirement((LC.C0185_EVU2,), RegisterPresence.RETURNED)
        )
        assert entity_exists(coord, defined) is True
        assert entity_exists(coord, returned) is False

    def test_any_of_needs_one_returned(self):
        keys = (LC.C0031_EVU_UNLOCKED, LC.C0185_EVU2)
        coord = _exists_coordinator(
            calculations={_name(LC.C0031_EVU_UNLOCKED): 1, _name(LC.C0185_EVU2): None}
        )
        any_of = _requiring(
            PresenceRequirement(keys, RegisterPresence.RETURNED, any_of=True)
        )
        every = _requiring(PresenceRequirement(keys, RegisterPresence.RETURNED))
        assert entity_exists(coord, any_of) is True
        assert entity_exists(coord, every) is False

    def test_all_needs_every_key(self):
        coord = _exists_coordinator(calculations={_name(LC.C0031_EVU_UNLOCKED): 1})
        descr = _requiring(PresenceRequirement((LC.C0031_EVU_UNLOCKED, LC.C0185_EVU2)))
        assert entity_exists(coord, descr) is False

    def test_unset_key_without_declaration_never_exists(self):
        coord = _exists_coordinator()
        assert (
            entity_exists(coord, LuxtronikSensorDescription(key=SensorKey.STATUS))
            is False
        )

    def test_disabled_group_never_exists(self):
        """The group switch goes through `entity_active`, registers or not."""
        coord = _exists_coordinator(parameters={_name(LP.P1030_SMART_GRID_SWITCH): 1})
        coord.config_entry = MagicMock()
        coord.config_entry.options = {
            CONF_DISABLED_ENTITY_GROUPS: [EntityGroup.AWAY_HEATING.value]
        }
        descr = LuxtronikSensorDescription(
            key=SensorKey.STATUS,
            luxtronik_key=LP.P1030_SMART_GRID_SWITCH,
            entity_group=EntityGroup.AWAY_HEATING,
        )
        assert entity_exists(coord, descr) is False


class TestActiveDescriptions:
    def test_no_data_yields_nothing(self):
        coord = _exists_coordinator(parameters={_name(LP.P1030_SMART_GRID_SWITCH): 1})
        coord.last_update_success = False
        descr = LuxtronikSensorDescription(
            key=SensorKey.STATUS, luxtronik_key=LP.P1030_SMART_GRID_SWITCH
        )
        assert active_descriptions(coord, [descr]) == []

    def test_filters_and_logs_missing(self, caplog):
        coord = _exists_coordinator(
            parameters={_name(LP.P1030_SMART_GRID_SWITCH): 1},
            calculations={_name(LC.C0031_EVU_UNLOCKED): 1},
        )
        first = LuxtronikSensorDescription(
            key=SensorKey.EVU_UNLOCKED, luxtronik_key=LC.C0031_EVU_UNLOCKED
        )
        missing = LuxtronikSensorDescription(
            key=SensorKey.EVU2, luxtronik_key=LC.C0185_EVU2
        )
        last = LuxtronikSensorDescription(
            key=SensorKey.SMART_GRID_STATUS, luxtronik_key=LP.P1030_SMART_GRID_SWITCH
        )
        with caplog.at_level("DEBUG", logger="custom_components.luxtronik2"):
            result = active_descriptions(coord, [first, missing, last])
        assert result == [first, last]
        assert str(LC.C0185_EVU2) in caplog.text


# ===========================================================================
# Stale data blocks (#906)
# ===========================================================================


def _sensor(luxtronik_key=LP.UNSET, **fields) -> LuxtronikSensorDescription:
    return LuxtronikSensorDescription(
        key=SensorKey.STATUS, luxtronik_key=luxtronik_key, **fields
    )


class TestEntityBlocks:
    """Which data blocks an entity reads, from what its description declares."""

    def test_own_parameter(self):
        assert entity_blocks(_sensor(LP.P0003_MODE_HEATING)) == {"parameters"}

    def test_own_calculation(self):
        assert entity_blocks(_sensor(LC.C0011_FLOW_OUT_TEMPERATURE)) == {"calculations"}

    def test_luxtronik_key_fields_count(self):
        desc = LuxtronikClimateDescription(
            key=SensorKey.STATUS,
            luxtronik_key=LP.P0003_MODE_HEATING,
            luxtronik_key_current_temperature=LC.C0227_ROOM_THERMOSTAT_TEMPERATURE,
        )
        assert entity_blocks(desc) == {"parameters", "calculations"}

    def test_required_registers_count(self):
        desc = _sensor(
            required_registers=(
                PresenceRequirement(keys=(LC.C0011_FLOW_OUT_TEMPERATURE,)),
            )
        )
        assert entity_blocks(desc) == {"calculations"}

    def test_extra_attributes_do_not_count(self):
        desc = _sensor(
            LP.P0003_MODE_HEATING,
            extra_attributes=(
                LuxtronikEntityAttributeDescription(
                    key=SA.STATUS_TEXT, luxtronik_key=LC.C0080_STATUS
                ),
            ),
        )
        assert entity_blocks(desc) == {"parameters"}

    def test_a_string_field_is_not_a_register(self):
        """Climate's current temperature can be a room sensor's entity id."""
        desc = LuxtronikClimateDescription(
            key=SensorKey.STATUS,
            luxtronik_key=LP.P0003_MODE_HEATING,
            luxtronik_key_current_temperature="sensor.living_room",
        )
        assert entity_blocks(desc) == {"parameters"}

    def test_a_parameter_named_by_another_enum(self):
        """The day selector names its registers in an enum of its own."""
        from custom_components.luxtronik2.const import LuxDaySelectorParameter

        desc = _sensor(LuxDaySelectorParameter.MONDAY)  # pyright: ignore[reportArgumentType]
        assert entity_blocks(desc) == {"parameters"}

    @pytest.mark.parametrize("unset", [LP.UNSET, LC.UNSET])
    def test_no_declared_register_reads_both(self, unset):
        assert entity_blocks(_sensor(unset)) == {"parameters", "calculations"}


class TestStaleBlockAvailability:
    """An entity is unavailable while a block it reads is stale."""

    @staticmethod
    def _entity(description, stale: frozenset[str]) -> LuxtronikEntity:
        data = replace(make_coordinator_data(), stale_blocks=stale)
        coord = _mock_coordinator(data)
        coord.last_update_success = True
        return LuxtronikEntity(coord, description, DeviceKey.heatpump)

    def test_unavailable_while_its_block_is_stale(self):
        stale = frozenset({"calculations"})
        assert not self._entity(_sensor(LC.C0011_FLOW_OUT_TEMPERATURE), stale).available
        assert self._entity(_sensor(LP.P0003_MODE_HEATING), stale).available

    def test_available_without_stale_blocks(self):
        entity = self._entity(_sensor(LC.C0011_FLOW_OUT_TEMPERATURE), frozenset())
        assert entity.available

    def test_stale_visibilities_change_nothing(self):
        stale = frozenset({"visibilities"})
        assert self._entity(_sensor(LP.UNSET), stale).available

    def test_failed_poll_stays_unavailable(self):
        entity = self._entity(_sensor(LP.P0003_MODE_HEATING), frozenset())
        entity.coordinator.last_update_success = False
        assert not entity.available

    def test_no_data_yet_follows_the_coordinator(self):
        entity = self._entity(_sensor(LP.P0003_MODE_HEATING), frozenset())
        entity.coordinator.data = None
        assert entity.available

    def test_blocks_follow_a_key_swapped_in_after_init(self):
        """Climate swaps its current temperature key in after __init__."""
        stale = frozenset({"calculations"})
        entity = self._entity(_sensor(LP.P0003_MODE_HEATING), stale)
        assert entity.available

        entity.entity_description = replace(
            entity.entity_description, luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE
        )

        assert not entity.available
