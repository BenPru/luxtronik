"""Tests for sensor entity classes (LuxtronikSensorEntity, StatusSensor, IndexSensor)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_TIMEOUT,
    PERCENTAGE,
    UnitOfElectricPotential,
    UnitOfTemperature,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import EntityCategory
from luxtronik.calculations import Calculations
import pytest

from conftest import make_coordinator, make_coordinator_data
from custom_components.luxtronik2 import gating, lux_overrides
from custom_components.luxtronik2.binary_sensor import LuxtronikBinarySensorEntity
from custom_components.luxtronik2.const import (
    AIR_INVERTER_MODELS,
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    OTHER_AIR_INVERTER_MODELS,
    DeviceKey,
    LuxCalculation as LC,
    LuxOperationMode,
    LuxParameter as LP,
    LuxRoomThermostatType,
    LuxSmartGridStatus,
    LuxStatus1Option,
    LuxStatus3Option,
    SensorAttrFormat,
    SensorAttrKey as SA,
    SensorKey,
)
from custom_components.luxtronik2.coordinator import LuxtronikCoordinator
from custom_components.luxtronik2.evu_helper import LuxtronikEVUTracker
from custom_components.luxtronik2.lux_overrides import parameters_to_add_update
from custom_components.luxtronik2.model import (
    LuxtronikBinarySensorEntityDescription,
    LuxtronikSensorDescription,
)
from custom_components.luxtronik2.sensor import (
    LuxtronikIndexSensor,
    LuxtronikRoomThermostatTypeSensor,
    LuxtronikSensorEntity,
    LuxtronikStatusSensorEntity,
)
from custom_components.luxtronik2.sensor_entities_predefined import (
    SENSORS,
    SENSORS_COP,
    SENSORS_INDEX,
    SENSORS_ROOM_THERMOSTAT_TYPE,
    SENSORS_SCOP,
    SENSORS_SOURCE_FLOW_ESTIMATE,
    SENSORS_STATUS,
    SENSORS_SUM,
)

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


def _mock_coordinator(data=None, *, last_update_success=True, firmware_series=3):
    if data is None:
        data = make_coordinator_data()
    coord = MagicMock()
    coord.data = data
    coord.last_update_success = last_update_success
    coord.entity_active.return_value = True
    coord.get_device.return_value = MagicMock()
    coord.firmware_series = firmware_series
    return coord


def _patch_entity(entity):
    entity.hass = MagicMock()
    entity.hass.config.time_zone = "UTC"
    entity.async_write_ha_state = MagicMock()
    entity.async_schedule_update_ha_state = MagicMock()


# ===========================================================================
# LuxtronikSensorEntity._handle_coordinator_update
# ===========================================================================


def _make_sensor(description=None, data=None, *, firmware_series=3):
    hass = MagicMock()
    entry = _mock_entry()
    coord = _mock_coordinator(data, firmware_series=firmware_series)
    if description is None:
        description = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
        )
    entity = LuxtronikSensorEntity(hass, entry, coord, description, DeviceKey.heatpump)
    _patch_entity(entity)
    return entity


class TestSensorHandleCoordinatorUpdate:
    def test_none_data_returns_early(self):
        entity = _make_sensor()
        entity.coordinator.data = None
        entity._handle_coordinator_update(None)
        entity.async_write_ha_state.assert_not_called()

    def test_value_none_sets_none(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": None})
        entity = _make_sensor(data=data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None

    def test_numeric_value_with_factor(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 30.0})
        desc = LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            factor=0.1,
            native_precision=1,
        )
        entity = _make_sensor(desc, data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 3.0

    def test_numeric_value_without_factor(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 25.5})
        entity = _make_sensor(data=data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 25.5

    def test_string_value_passthrough(self):
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": "some_str"})
        entity = _make_sensor(data=data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == "some_str"

    def test_error_reason_passthrough(self):
        data = make_coordinator_data(calculations={"ID_WEB_ERROR_Nr0": 42})
        desc = LuxtronikSensorDescription(
            key=SensorKey.ERROR_REASON,
            luxtronik_key=LC.C0100_ERROR_REASON,
            device_key=DeviceKey.heatpump,
        )
        entity = _make_sensor(desc, data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 42


class TestSensorDisplayPrecision:
    """native_precision also sets how HA displays the state.

    round(x, 0) still returns a float, so without a display precision
    an rpm reading showed as "311.0 rpm" (#874).
    """

    @staticmethod
    def _description(**kwargs) -> LuxtronikSensorDescription:
        return LuxtronikSensorDescription(
            key=SensorKey.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heatpump,
            **kwargs,
        )

    def test_native_precision_sets_display_precision(self):
        entity = _make_sensor(self._description(native_precision=0))
        assert entity.suggested_display_precision == 0

    def test_explicit_display_precision_wins(self):
        entity = _make_sensor(
            self._description(native_precision=2, suggested_display_precision=1)
        )
        assert entity.suggested_display_precision == 1

    def test_no_precision_leaves_display_unset(self):
        entity = _make_sensor(self._description())
        assert entity.suggested_display_precision is None


# ===========================================================================
# LuxtronikStatusSensorEntity._handle_coordinator_update
# ===========================================================================


def _make_status_sensor(data=None, description=None):
    hass = MagicMock()
    entry = _mock_entry()
    if data is None:
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_HauptMenuStatus_Zeile1": "heatpump_running",
                "ID_WEB_HauptMenuStatus_Zeile3": "heating",
                "ID_WEB_ZUPout": 0,
            },
        )
    coord = _mock_coordinator(data)
    if description is None:
        description = LuxtronikSensorDescription(
            key=SensorKey.STATUS,
            luxtronik_key=LC.C0080_STATUS,
            device_key=DeviceKey.heatpump,
        )
    entity = LuxtronikStatusSensorEntity(
        hass, entry, coord, description, DeviceKey.heatpump
    )
    _patch_entity(entity)
    entity._get_entity_translations = MagicMock(return_value={})
    return entity


async def test_recalculate_evu_replays_history_in_local_time():
    entity = _make_status_sensor()
    entity.hass.config.components = {"recorder"}
    end = datetime(2026, 11, 23, 8, tzinfo=UTC)
    states = [
        State(
            entity.entity_id,
            value,
            last_changed=datetime(2026, 11, 22, hour, tzinfo=UTC),
        )
        for value, hour in (
            ("heating", 8),
            ("evu", 11),
            ("heating", 13),
            ("evu", 17),
            ("no_request", 19),
        )
    ]
    entity._evu_tracker._evu_days = [1]
    recorder = MagicMock()
    recorder.async_add_executor_job = AsyncMock(return_value={entity.entity_id: states})
    with (
        patch(
            "custom_components.luxtronik2.sensor.get_instance", return_value=recorder
        ),
        patch("custom_components.luxtronik2.sensor.dt_util.utcnow", return_value=end),
        patch(
            "custom_components.luxtronik2.sensor.dt_util.as_local",
            side_effect=lambda stamp: stamp + timedelta(hours=1),
        ),
    ):
        await entity.async_recalculate_evu()
    attrs = entity._attr_extra_state_attributes
    assert attrs[SA.EVU_FIRST_START_TIME] == "12:00"
    assert attrs[SA.EVU_FIRST_END_TIME] == "14:00"
    assert attrs[SA.EVU_SECOND_START_TIME] == "18:00"
    assert attrs[SA.EVU_SECOND_END_TIME] == "20:00"
    assert attrs[SA.EVU_DAYS] == "Sunday"
    query = recorder.async_add_executor_job.call_args.args[0]
    assert query.args == (entity.hass, end - timedelta(days=7), end)
    assert query.keywords["entity_id"] == entity.entity_id
    assert query.keywords["include_start_time_state"]


@pytest.mark.parametrize("states", [[], ["unavailable", "unknown"]])
async def test_recalculate_empty_history_keeps_existing_schedule(states):
    entity = _make_status_sensor()
    entity.hass.config.components = {"recorder"}
    original = entity._evu_tracker
    recorder = MagicMock()
    recorder.async_add_executor_job = AsyncMock(
        return_value={
            entity.entity_id: [State(entity.entity_id, state) for state in states]
        }
    )
    with (
        patch(
            "custom_components.luxtronik2.sensor.get_instance", return_value=recorder
        ),
        pytest.raises(ServiceValidationError),
    ):
        await entity.async_recalculate_evu()
    assert entity._evu_tracker is original
    entity.async_write_ha_state.assert_not_called()


async def test_recalculate_without_evu_clears_obsolete_schedule():
    entity = _make_status_sensor()
    entity.hass.config.components = {"recorder"}
    entity._evu_tracker._evu_days = [1]
    recorder = MagicMock()
    recorder.async_add_executor_job = AsyncMock(
        return_value={entity.entity_id: [State(entity.entity_id, "heating")]}
    )
    with patch(
        "custom_components.luxtronik2.sensor.get_instance", return_value=recorder
    ):
        await entity.async_recalculate_evu()
    assert entity._attr_extra_state_attributes[SA.EVU_DAYS] == ""


async def test_recalculate_requires_recorder():
    entity = _make_status_sensor()
    entity.hass.config.components = set()
    with pytest.raises(ServiceValidationError):
        await entity.async_recalculate_evu()


def test_live_connection_failure_does_not_create_an_evu_end():
    entity = _make_status_sensor()
    entity._evu_tracker.update("heating", datetime(2026, 11, 16, 8))
    entity._evu_tracker.update("evu", datetime(2026, 11, 16, 12))
    entity.coordinator.last_update_success = False
    entity._handle_coordinator_update()
    entity.coordinator.last_update_success = True
    entity._handle_coordinator_update()
    assert entity._attr_extra_state_attributes[SA.EVU_FIRST_END_TIME] == ""


async def test_status_extra_restore_data_is_applied_before_first_update():
    entity = _make_status_sensor()
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    tracker.update("evu", datetime(2026, 11, 16, 12))
    tracker.update("heating", datetime(2026, 11, 16, 14))
    entity._evu_tracker = tracker
    stored = entity.extra_restore_state_data
    restored = _make_status_sensor()
    restored.async_get_last_state = AsyncMock(return_value=None)
    restored.async_get_last_extra_data = AsyncMock(return_value=stored)
    with (
        patch(
            "homeassistant.helpers.update_coordinator.CoordinatorEntity.async_added_to_hass",
            new_callable=AsyncMock,
        ),
        patch("custom_components.luxtronik2.base.async_dispatcher_connect"),
    ):
        await restored.async_added_to_hass()
    assert restored._attr_extra_state_attributes[SA.EVU_FIRST_START_TIME] == "12:00"
    assert restored._attr_extra_state_attributes[SA.EVU_FIRST_END_TIME] == "14:00"
    assert restored._attr_extra_state_attributes[SA.EVU_DAYS] == "Monday"


class TestStatusSensorUpdate:
    def test_normal_status_update(self):
        entity = _make_status_sensor()
        entity._handle_coordinator_update()
        entity.async_write_ha_state.assert_called()

    def test_workaround_compressor_heating_up_no_request(self):
        """When sl1 is compressor_heating_up (raw 7) and sl3 is no_request,
        override to no_request."""
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_HauptMenuStatus_Zeile1": LuxStatus1Option.compressor_heating_up,
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_ZUPout": 0,
            },
        )
        entity = _make_status_sensor(data)
        entity._last_state = "heating"
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == LuxOperationMode.no_request

    def test_workaround_thermal_desinfection(self):
        """Thermal desinfection maps to domestic_water."""
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_HauptMenuStatus_Zeile1": "heatpump_running",
                "ID_WEB_HauptMenuStatus_Zeile3": "thermal desinfection",
                "ID_WEB_ZUPout": 0,
            },
        )
        entity = _make_status_sensor(data)
        entity._last_state = "heating"
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == LuxOperationMode.domestic_water

    def test_workaround_second_heat_source_domestic_water(self):
        """When sl3=no_request, AddHeat and DHW_recirculation → domestic_water."""
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 1,
                "ID_WEB_HauptMenuStatus_Zeile1": "heatpump_running",
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_ZUPout": 0,
                "ID_WEB_BUPout": 1,
            },
        )
        entity = _make_status_sensor(data)
        entity._last_state = "heating"
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == LuxOperationMode.domestic_water


# ===========================================================================
# SmartGrid status
# ===========================================================================


class TestSmartGridStatus:
    def _make_smartgrid_sensor(self, evu=0, evu2=0, smartgrid_enabled="plus_minus"):
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_SmartGrid": smartgrid_enabled,
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_EVUin": evu,
                "ID_WEB_HZIO_EVU2": evu2,
                "ID_WEB_HauptMenuStatus_Zeile1": "heatpump_running",
                "ID_WEB_HauptMenuStatus_Zeile3": "heating",
                "ID_WEB_ZUPout": 0,
            },
        )
        desc = LuxtronikSensorDescription(
            key=SensorKey.SMART_GRID_STATUS,
            luxtronik_key=LC.UNSET,
            device_key=DeviceKey.heatpump,
        )
        entity = _make_status_sensor(data, desc)
        return entity

    def test_smartgrid_disabled(self):
        entity = self._make_smartgrid_sensor(smartgrid_enabled="off")
        entity._handle_coordinator_update()
        assert entity.available is False
        assert entity._attr_native_value is None

    def test_smartgrid_enabled_is_available(self):
        entity = self._make_smartgrid_sensor()
        entity._handle_coordinator_update()
        assert entity.available is True

    def test_smartgrid_enabled_but_coordinator_update_failed(self):
        entity = self._make_smartgrid_sensor()
        entity._handle_coordinator_update()
        entity.coordinator.last_update_success = False
        assert entity.available is False

    def test_other_status_sensor_available_tracks_coordinator_only(self):
        entity = _make_status_sensor()
        entity._handle_coordinator_update()
        entity.coordinator.last_update_success = True
        assert entity.available is True
        entity.coordinator.last_update_success = False
        assert entity.available is False

    def test_smartgrid_locked(self):
        entity = self._make_smartgrid_sensor(evu=1, evu2=0)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.locked

    def test_smartgrid_reduced(self):
        entity = self._make_smartgrid_sensor(evu=0, evu2=0)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.reduced

    def test_smartgrid_normal(self):
        entity = self._make_smartgrid_sensor(evu=0, evu2=1)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.normal

    def test_smartgrid_increased(self):
        entity = self._make_smartgrid_sensor(evu=1, evu2=1)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.increased

    def test_sg_1_0_both_contacts_closed_is_a_start_command(self):
        """Mode 2's fourth row is Anlaufbefehl, not increased operation."""
        entity = self._make_smartgrid_sensor(evu=1, evu2=1, smartgrid_enabled="sg_1_0")
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.start_command

    def test_sg_1_1_both_contacts_closed_is_power_limitation(self):
        """The #669 unit: mode 3 limits power where the "+/-" table promises
        increased operation, which is why the pump appeared to lock up."""
        entity = self._make_smartgrid_sensor(evu=1, evu2=1, smartgrid_enabled="sg_1_1")
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.power_limitation

    def test_sg_1_1_single_contact_is_power_limitation_not_evu_lock(self):
        entity = self._make_smartgrid_sensor(evu=1, evu2=0, smartgrid_enabled="sg_1_1")
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.power_limitation

    def test_manual_evu2_drives_the_status(self):
        """#500: Zaschii's MSW2-9S sits at state 3 with SG2 wired closed, while
        calc 185 reads 0 and so reports state 2."""
        entity = self._make_smartgrid_sensor(evu=0, evu2=0)
        entity.coordinator.data.evu2_manual = True
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.normal

    def test_sg_1_0_open_contacts_are_normal_operation(self):
        """Mode 2 has no reduced state - both open is plain normal operation."""
        entity = self._make_smartgrid_sensor(evu=0, evu2=0, smartgrid_enabled="sg_1_0")
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.normal

    def test_smartgrid_icon_by_state(self):
        """SmartGrid sensor no longer sets _attr_icon — icons come from icons.json."""
        desc = LuxtronikSensorDescription(
            key=SensorKey.SMART_GRID_STATUS,
            luxtronik_key=LC.UNSET,
            device_key=DeviceKey.heatpump,
        )
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_SmartGrid": "plus_minus",
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_EVUin": 0,
                "ID_WEB_HZIO_EVU2": 1,
                "ID_WEB_HauptMenuStatus_Zeile1": "heatpump_running",
                "ID_WEB_HauptMenuStatus_Zeile3": "heating",
                "ID_WEB_ZUPout": 0,
            },
        )
        entity = _make_status_sensor(data, desc)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.normal
        # Icon is resolved from icons.json, not set in code
        assert not hasattr(entity, "_attr_icon") or entity._attr_icon is None


# ===========================================================================
# StatusSensor._build_status_text
# ===========================================================================


def _status_text_data(**calc_overrides):
    calculations = {
        "ID_WEB_HauptMenuStatus_Zeit": 4980,  # 1h 23m
        "ID_WEB_HauptMenuStatus_Zeile1": "heatpump_running",
        "ID_WEB_HauptMenuStatus_Zeile2": "heating",
    }
    calculations.update(calc_overrides)
    return make_coordinator_data(calculations=calculations)


class TestBuildStatusText:
    def test_returns_empty_when_status_time_none(self):
        data = _status_text_data(**{"ID_WEB_HauptMenuStatus_Zeit": None})
        entity = _make_status_sensor(data)
        result = entity._build_status_text()
        assert result == ""

    def test_returns_empty_when_line1_none(self):
        data = _status_text_data(**{"ID_WEB_HauptMenuStatus_Zeile1": None})
        entity = _make_status_sensor(data)
        result = entity._build_status_text()
        assert result == ""

    def test_returns_empty_when_line2_none(self):
        data = _status_text_data(**{"ID_WEB_HauptMenuStatus_Zeile2": None})
        entity = _make_status_sensor(data)
        result = entity._build_status_text()
        assert result == ""

    def test_returns_empty_in_a_fault(self):
        """Line 2 code 2 is the error text's second line, not "since"/"in":
        there is no time span to describe, as when it decoded to None."""
        data = _status_text_data(**{"ID_WEB_HauptMenuStatus_Zeile2": "fault"})
        entity = _make_status_sensor(data)
        assert entity._build_status_text() == ""

    def test_returns_full_text_when_all_present(self):
        entity = _make_status_sensor(_status_text_data())
        entity._attr_native_value = LuxOperationMode.heating
        entity._get_entity_translations.return_value = {
            f"component.{DOMAIN}.entity.sensor.status_line_1.state.heatpump_running": "HP Running",
            f"component.{DOMAIN}.entity.sensor.status_line_2.state.heating": "Heating",
        }
        result = entity._build_status_text()
        assert "HP Running" in result
        assert "Heating" in result
        assert "1:23" in result

    def test_get_entity_translations_uses_public_helper(self):
        """_get_entity_translations must use the public translation helper, not
        the private platform.platform_data.platform_translations attribute."""
        entity = _make_status_sensor()
        entity._get_entity_translations = (
            LuxtronikStatusSensorEntity._get_entity_translations.__get__(entity)
        )
        entity.hass.config.language = "en"
        with patch(
            "custom_components.luxtronik2.sensor.async_get_cached_translations"
        ) as mock_get_translations:
            mock_get_translations.return_value = {"some.key": "value"}
            result = entity._get_entity_translations()
        mock_get_translations.assert_called_once_with(
            entity.hass, "en", "entity", DOMAIN
        )
        assert result == {"some.key": "value"}

    def test_reflects_sibling_entity_renames(self):
        """Status text is unaffected by the sibling sensor entities being renamed."""
        entity = _make_status_sensor(_status_text_data())
        entity._get_entity_translations.return_value = {
            f"component.{DOMAIN}.entity.sensor.status_line_1.state.heatpump_running": "HP Running",
            f"component.{DOMAIN}.entity.sensor.status_line_2.state.heating": "Heating",
        }
        result = entity._build_status_text()
        assert "HP Running" in result
        assert "Heating" in result
        entity.hass.states.get.assert_not_called()


# ===========================================================================
# LuxtronikIndexSensor
# ===========================================================================


class TestIndexSensor:
    def _make_index_sensor(self):
        from custom_components.luxtronik2.sensor_entities_predefined import (
            SENSORS_INDEX,
        )

        data = make_coordinator_data()
        hass = MagicMock()
        entry = _mock_entry()
        coord = _mock_coordinator(data)
        desc = SENSORS_INDEX[0]  # SWITCHOFF_REASON
        entity = LuxtronikIndexSensor(hass, entry, coord, desc, DeviceKey.heatpump)
        _patch_entity(entity)

        def get_value_side_effect(key):
            mapping = {
                str(desc.luxtronik_key_timestamp).format(ID=0): 1700000000,
                str(desc.luxtronik_key_timestamp).format(ID=1): 1700000100,
                str(desc.luxtronik_key_timestamp).format(ID=2): 1700000200,
                str(desc.luxtronik_key_timestamp).format(ID=3): 1700000300,
                str(desc.luxtronik_key_timestamp).format(ID=4): 1700000400,
                str(desc.luxtronik_key).format(ID=0): 10,
                str(desc.luxtronik_key).format(ID=1): 20,
                str(desc.luxtronik_key).format(ID=2): 30,
                str(desc.luxtronik_key).format(ID=3): 40,
                str(desc.luxtronik_key).format(ID=4): 50,
            }
            return mapping.get(key)

        coord.get_value.side_effect = get_value_side_effect
        return entity

    def test_handle_coordinator_update(self):
        entity = self._make_index_sensor()
        entity._handle_coordinator_update()
        assert entity._attr_native_value == 50
        entity.async_write_ha_state.assert_called()

    def test_format_time_none(self):
        entity = self._make_index_sensor()
        assert entity.format_time(None) is None

    def test_format_time_valid(self):
        entity = self._make_index_sensor()
        result = entity.format_time(1700000000)
        assert isinstance(result, datetime)
        assert result.tzinfo == UTC


# ===========================================================================
# sensor.py — icon fallback in smart grid (line 391)
# ===========================================================================


class TestSensorSmartGridIconFallback:
    def test_icon_not_set_when_no_icon_by_state(self):
        """SmartGrid sensor delegates icon resolution to icons.json."""
        data = make_coordinator_data(
            parameters={"ID_Einst_SmartGrid": "plus_minus"},
            calculations={
                "ID_WEB_EVU": 0,
                "ID_WEB_EVU2": 1,
            },
        )
        desc = LuxtronikSensorDescription(
            key=SensorKey.SMART_GRID_STATUS,
            luxtronik_key=LC.UNSET,
            device_key=DeviceKey.heatpump,
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entity = LuxtronikStatusSensorEntity(
            MagicMock(), entry, coord, desc, DeviceKey.heatpump
        )
        _patch_entity(entity)
        entity._handle_coordinator_update(data)
        # Icon is resolved from icons.json, not set in code
        assert not hasattr(entity, "_attr_icon") or entity._attr_icon is None


def _make_binary_sensor(description=None, data=None):
    hass = MagicMock()
    entry = _mock_entry()
    coord = _mock_coordinator(data)
    if description is None:
        description = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
        )
    entity = LuxtronikBinarySensorEntity(
        hass, entry, coord, description, DeviceKey.heatpump
    )
    _patch_entity(entity)
    return entity


# ===========================================================================
# LuxtronikBinarySensorEntity.compute_is_on
# ===========================================================================


class TestBinarySensorComputeIsOn:
    def test_disturbance_output_fault_detection_error_changed_before(self):
        """When disturbance_output is ON and error_reason changed before, it's a real fault."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_ZW2SSTout": True,
                "ID_WEB_ERROR_Nr0": 42,
            }
        )
        desc = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
        )
        entity = _make_binary_sensor(desc, data)

        disturbance_state = MagicMock()
        disturbance_state.last_changed = datetime(2026, 1, 1, 12, 0, 1)
        error_state = MagicMock()
        error_state.last_changed = datetime(2026, 1, 1, 12, 0, 0)

        def get_side_effect(entity_id):
            if entity_id == entity.entity_id:
                return disturbance_state
            if entity_id.endswith("_error_reason"):
                return error_state
            return None

        entity.hass.states.get.side_effect = get_side_effect

        entity._handle_coordinator_update(data)
        assert entity.is_on is False

    def test_disturbance_output_timestamp_comparison_exception(self):
        """Exception during timestamp comparison falls back to default computation."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_ZW2SSTout": True,
                "ID_WEB_ERROR_Nr0": 42,
            }
        )
        desc = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
            on_state=True,
        )
        entity = _make_binary_sensor(desc, data)

        disturbance_state = MagicMock()
        type(disturbance_state).last_changed = property(
            lambda self: (_ for _ in ()).throw(AttributeError("no last_changed"))
        )
        error_state = MagicMock()
        error_state.last_changed = datetime(2026, 1, 1, 12, 0, 0)

        def get_side_effect(entity_id):
            if entity_id == entity.entity_id:
                return disturbance_state
            if entity_id.endswith("_error_reason"):
                return error_state
            return None

        entity.hass.states.get.side_effect = get_side_effect

        entity._handle_coordinator_update(data)
        assert entity.is_on is True

    def test_disturbance_output_fault_detection_equal_timestamps(self):
        """When disturbance_output is ON and error_reason changed at same time, it's a real fault."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_ZW2SSTout": True,
                "ID_WEB_ERROR_Nr0": 42,
            }
        )
        desc = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
        )
        entity = _make_binary_sensor(desc, data)

        disturbance_state = MagicMock()
        disturbance_state.last_changed = datetime(2026, 1, 1, 12, 0, 0)
        error_state = MagicMock()
        error_state.last_changed = datetime(2026, 1, 1, 12, 0, 0)

        def get_side_effect(entity_id):
            if entity_id == entity.entity_id:
                return disturbance_state
            if entity_id.endswith("_error_reason"):
                return error_state
            return None

        entity.hass.states.get.side_effect = get_side_effect

        entity._handle_coordinator_update(data)
        assert entity.is_on is True

    def test_disturbance_output_missing_states(self):
        """When disturbance or error state is missing, fall back to default computation."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_ZW2SSTout": True,
            }
        )
        desc = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
            on_state=True,
        )
        entity = _make_binary_sensor(desc, data)

        def get_side_effect(entity_id):
            return None

        entity.hass.states.get.side_effect = get_side_effect

        entity._handle_coordinator_update(data)
        assert entity.is_on is True

    def test_disturbance_output_off_uses_default_computation(self):
        """When disturbance_output is OFF, use default computation."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_ZW2SSTout": False,
            }
        )
        desc = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
            on_state=True,
        )
        entity = _make_binary_sensor(desc, data)
        _patch_entity(entity)

        entity._handle_coordinator_update(data)
        assert entity.is_on is False

    def test_disturbance_output_on_uses_default_when_no_error_reason(self):
        """When disturbance_output is ON but no error_reason entity, use default computation."""
        data = make_coordinator_data(
            calculations={
                "ID_WEB_ZW2SSTout": True,
            }
        )
        desc = LuxtronikBinarySensorEntityDescription(
            key=SensorKey.DISTURBANCE_OUTPUT,
            luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
            device_key=DeviceKey.heatpump,
            on_state=True,
        )
        entity = _make_binary_sensor(desc, data)

        disturbance_state = MagicMock()
        disturbance_state.last_changed = datetime(2026, 1, 1, 12, 0, 0)

        def get_side_effect(entity_id):
            if entity_id == entity.entity_id:
                return disturbance_state
            return None

        entity.hass.states.get.side_effect = get_side_effect

        entity._handle_coordinator_update(data)
        assert entity.is_on is True


# ===========================================================================
# Energy input sensors: Energy.from_heatpump() divides raw by 10; the
# description's `factor` must supply the remaining /10 (raw is in "kWh/10"
# units per Bouni/python-luxtronik), not another /100. Regression test for
# the double-scaling bug introduced in 461875c, where factor=0.01 combined
# with Energy's own /10 produced values 10x too low.
# ===========================================================================


def _energy_input_case(
    sensor_key: SensorKey,
) -> tuple[LuxtronikSensorDescription, object]:
    description = next(d for d in SENSORS if d.key == sensor_key)
    raw_name = description.luxtronik_key.rsplit(".", 1)[1]
    datatype = next(
        dt for dt in parameters_to_add_update.values() if dt.name == raw_name
    )
    return description, datatype


def _assert_raw_converts_to(
    sensor_key: SensorKey, raw_value: int, expected: float
) -> None:
    """Push a raw register value through the real datatype and description."""
    # Production applies the library overrides before any read (see
    # connect_and_get_coordinator); some registers are only known by the
    # name those overrides install, so the lookup below needs them too.
    lux_overrides.update_Luxtronik_Parameters()
    description = next(d for d in SENSORS if d.key == sensor_key)
    raw_name = description.luxtronik_key.rsplit(".", 1)[1]
    datatype = Calculations().get(raw_name)
    converted = datatype.from_heatpump(raw_value)
    group, sensor_id = description.luxtronik_key.split(".", 1)
    data = make_coordinator_data(**{group: {sensor_id: converted}})
    entity = _make_sensor(description, data)
    entity._handle_coordinator_update(data)
    assert entity._attr_native_value == expected


class TestLastDefrostSensor:
    """P1119 `LAST_DEFROST_TIMESTAMP` as a timestamp sensor on the heat pump.

    Populated only on V3-series air units (7 of 30 corpus pumps, all
    V3.88-V3.92); every V1/V2 air unit reads 0 even with a live defrost
    timer, so the entity is gated on the register holding a value.
    """

    def _description(self):
        return next(d for d in SENSORS if d.key == SensorKey.LAST_DEFROST)

    def test_description(self):
        description = self._description()
        assert description.luxtronik_key == LP.P1119_LAST_DEFROST_TIMESTAMP
        assert description.luxtronik_key == "parameters.LAST_DEFROST_TIMESTAMP"
        assert description.device_key is DeviceKey.heatpump
        assert description.device_class is SensorDeviceClass.TIMESTAMP
        assert description.state_class is None
        assert description.entity_category is None
        assert description.exists_when == ((description.luxtronik_key, "!= 0"),)

    def test_state_is_the_aware_datetime_from_the_register(self):
        lux_overrides.update_Luxtronik_Parameters()
        description = self._description()
        from luxtronik.parameters import Parameters

        converted = Parameters.parameters[1119].from_heatpump(1753190960)
        data = make_coordinator_data(parameters={"LAST_DEFROST_TIMESTAMP": converted})
        entity = _make_sensor(description, data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == datetime(
            2025, 7, 22, 13, 29, 20, tzinfo=UTC
        )
        assert entity.native_value.tzinfo is not None

    def test_never_defrosted_reads_unknown(self):
        description = self._description()
        data = make_coordinator_data(parameters={"LAST_DEFROST_TIMESTAMP": None})
        entity = _make_sensor(description, data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None


class TestVentilationStageSetpoints:
    """The four ventilation stages hold the configured airflow in m3/h: the
    library types them Unknown/UINT32, so no conversion runs and the raw
    register is the value. #729's LWC407 (400 m3/h unit) read 130 / 200 / 250
    against fan outputs of 32.5 % / 50.0 % / 62.5 % at the same moments.
    They stay read-only - that is one system, and a `number` would commit to
    the scale before writing real airflow."""

    STAGE_KEYS = (
        SensorKey.VENTILATION_STAGE_HUMIDITY_PROTECTION,
        SensorKey.VENTILATION_STAGE_REDUCED,
        SensorKey.VENTILATION_STAGE_NOMINAL,
        SensorKey.VENTILATION_STAGE_INTENSIVE,
    )

    def test_stages_are_airflow_and_unscaled(self):
        for key in self.STAGE_KEYS:
            description = next(d for d in SENSORS if d.key == key)
            assert (
                description.native_unit_of_measurement
                == UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR
            )
            assert description.device_class == SensorDeviceClass.VOLUME_FLOW_RATE
            assert description.factor is None
            assert description.device_key == DeviceKey.ventilation

    def test_stage_value_is_the_raw_register(self):
        """130/200/250 on #729's controller, passed through untouched. The
        intensive value is synthetic - that stage is not reachable through the
        mode parameter there, so it was never observed."""
        for key, raw in zip(self.STAGE_KEYS, (130, 200, 250, 400), strict=True):
            description = next(d for d in SENSORS if d.key == key)
            group, sensor_id = description.luxtronik_key.split(".", 1)
            data = make_coordinator_data(**{group: {sensor_id: raw}})
            entity = _make_sensor(description, data)
            entity._handle_coordinator_update(data)
            assert entity._attr_native_value == raw


class TestAnalogOutScaling:
    """The analog outputs are per mille of a 10 V full scale: the library's
    Voltage datatype (raw / 10) lands on 0-100 and the description's `factor`
    supplies the remaining tenth. Dropping the factor reports raw 1000 as
    100 V on a 10 V output - across 45 diagnostics dumps AnalogOut1-4 never
    exceed 100.0 and cluster on 0.0 / 50.0 / 100.0 (#729)."""

    def test_analog_out1_scaling(self):
        _assert_raw_converts_to(SensorKey.ANALOG_OUT1, 1000, 10.0)

    def test_analog_out2_scaling(self):
        _assert_raw_converts_to(SensorKey.ANALOG_OUT2, 550, 5.5)

    def test_analog_outs_are_volts(self):
        """0/50/100 is equally round read as percent, so the dumps alone
        cannot settle volts vs percent. #729's controller web UI does:
        AnalogOut2 85.0 displays as 8.50 V, AnalogOut3 50.0 as 5.00 V. The
        factor only makes sense alongside volts, so the two are asserted
        together."""
        for key in (SensorKey.ANALOG_OUT1, SensorKey.ANALOG_OUT2):
            description = next(d for d in SENSORS if d.key == key)
            assert description.device_class == SensorDeviceClass.VOLTAGE
            assert (
                description.native_unit_of_measurement == UnitOfElectricPotential.VOLT
            )
            assert description.factor == 0.1


class TestVentilationFanScaling:
    """The fan outputs share the analog outputs' per-mille encoding but are
    reported as a modulation percentage without a `factor`: the value handed
    out is the undivided register, and #729's controller displays 3.25 V where
    this integration shows 32.5 - correct as percent of the 10 V scale, ten
    times too large as volts. Raw values from that LWC407."""

    def test_supply_fan_scaling(self):
        """340 in the reduced ventilation stage."""
        _assert_raw_converts_to(SensorKey.VENTILATION_SUPPLY_FAN, 340, 34.0)

    def test_exhaust_fan_scaling(self):
        """625 on the exhaust channel in the nominal stage."""
        _assert_raw_converts_to(SensorKey.VENTILATION_EXHAUST_FAN, 625, 62.5)

    def test_fans_are_percent_without_factor(self):
        for key in (
            SensorKey.VENTILATION_SUPPLY_FAN,
            SensorKey.VENTILATION_EXHAUST_FAN,
        ):
            description = next(d for d in SENSORS if d.key == key)
            assert description.native_unit_of_measurement == PERCENTAGE
            assert description.device_class is None
            assert description.factor is None


class TestEnergyInputScaling:
    """The 0.01 kWh counter family - energy input on 1136/1137/1138/1139 and
    cooling heat quantity on 1135 - is registered with the Energy2 datatype,
    which is the whole conversion, so none of the descriptions carries a
    `factor`.

    The scale was measured in #734, not read off upstream's "kWh/10" note
    (which claims /10 for these registers and is wrong): regressing the
    heat-quantity calculations on these counters across 19 diagnostics
    snapshots of one MSW4-16 gives a marginal COP of 6.4 for heating and 3.8
    for DHW at 0.01 kWh per count - and 0.64 / 0.38 at 0.1 kWh per count,
    which no compressor can achieve. The raw values below are from that same
    series.
    """

    def _assert_raw_converts_to(
        self, sensor_key: SensorKey, raw_value: int, expected_kwh: float
    ) -> None:
        description, datatype = _energy_input_case(sensor_key)
        converted = datatype.from_heatpump(raw_value)
        group, sensor_id = description.luxtronik_key.split(".", 1)
        data = make_coordinator_data(**{group: {sensor_id: converted}})
        entity = _make_sensor(description, data)
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == expected_kwh

    def test_heat_energy_input_scaling(self):
        self._assert_raw_converts_to(SensorKey.HEAT_ENERGY_INPUT, 269938, 2699.38)

    def test_dhw_energy_input_scaling(self):
        self._assert_raw_converts_to(SensorKey.DHW_ENERGY_INPUT, 66818, 668.18)

    def test_cooling_energy_input_scaling(self):
        self._assert_raw_converts_to(SensorKey.COOLING_ENERGY_INPUT, 12345, 123.45)

    def test_cooling_heat_amount_scaling(self):
        """The reading that identified 1135: the #752 LD5 showed 410381 counts
        against 4103.8 kWh on the controller's own Energie page, read alongside
        the cooling energy input on the same unit. It had sat as
        Unknown_Parameter_1135 because a unit that never cools reads 0 there.

        The only display comparison for this register, but not the only
        evidence - see test_implied_cooling_power_is_physical.
        """
        self._assert_raw_converts_to(SensorKey.COOLING_HEAT_AMOUNT, 410381, 4103.81)

    def test_pool_energy_input_scaling(self):
        """The only reading of 1138 there is: the #752 unit showed 113191
        counts against 1131.9 kWh on the controller's own page, which is what
        identified the register in the first place.
        """
        self._assert_raw_converts_to(SensorKey.POOL_ENERGY_INPUT, 113191, 1131.91)

    def test_pool_heat_amount_scaling(self):
        """The pool counters were read off the same page at the same moment:
        calculation 153 showed 4364.1 kWh, so it is 0.1 kWh per count like its
        siblings 151 and 152 and needs nothing beyond the Energy datatype.

        Deliberately the module-level helper rather than this class's method of
        the same name: 153 is a calculation, and the method resolves datatypes
        through parameters_to_add_update, which holds no calculations.
        """
        _assert_raw_converts_to(SensorKey.POOL_HEAT_AMOUNT, 43641, 4364.1)

    def _converted_value(self, sensor_key: SensorKey, raw_value: int) -> float:
        description, datatype = _energy_input_case(sensor_key)
        converted = datatype.from_heatpump(raw_value)
        group, sensor_id = description.luxtronik_key.split(".", 1)
        data = make_coordinator_data(**{group: {sensor_id: converted}})
        entity = _make_sensor(description, data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_implied_cop_is_physical(self):
        """Guards the whole chain - datatype plus description - against a
        factor-of-ten change: over the window covered by the #734 series the
        unit put out 17345.0 kWh of heating heat for 269232 counts of input
        and 2680.7 kWh of DHW heat for 69627 counts, which has to come out as
        a COP above 1 and below the ~8 no air-source unit exceeds seasonally.
        """
        for sensor_key, counts, heat_kwh in (
            (SensorKey.HEAT_ENERGY_INPUT, 269232, 17345.0),
            (SensorKey.DHW_ENERGY_INPUT, 69627, 2680.7),
        ):
            cop = heat_kwh / self._converted_value(sensor_key, counts)
            assert 1.0 < cop < 8.0

    def test_cooling_counters_are_gated_on_having_counted(self):
        """Both cooling counters sit behind "!= 0.0" because most cooling
        installations never move them. Of the 11 units in the diagnostics
        corpus with cooling operating hours, 8 read exactly 0 in both
        registers - one of them after 10647 hours of cooling - so without the
        gate the majority of cooling-capable units gain two entities that can
        only ever report zero.

        The two are gated identically because they move together: no unit in
        the corpus has one counting while the other stays at 0.
        """
        for key in (SensorKey.COOLING_HEAT_AMOUNT, SensorKey.COOLING_ENERGY_INPUT):
            description = next(d for d in SENSORS if d.key == key)
            assert description.exists_when == ((description.luxtronik_key, "!= 0.0"),)

    def test_implied_cooling_power_is_physical(self):
        """1135's scale is measured against a controller display on one unit
        only, so this pins it from the other direction across every unit in
        the diagnostics corpus whose cooling counters have moved - the LD5
        that carries the display reading plus two series-3 machines, which is
        what rules out the per-series split that 1059 turned out to need in
        this same issue.

        Dividing the cooling heat quantity by the cooling operating hours
        gives the average thermal power the unit sustained over its whole
        cooling life, which cannot approach its rated capacity - no machine
        runs flat out every hour it is enabled. At 0.01 kWh per count the
        three units give 1.5, 5.6 and 4.0 kW, ordinary domestic figures. At
        0.1 they give 15.0, 55.9 and 40.4 kW sustained averages, beyond the
        rated output of anything in the corpus.

        A plausibility bound rather than a proof - unlike the COP-below-1
        argument above, a factor of ten is the only drift it can catch.
        """
        for counts, input_counts, cooling_seconds in (
            # diagnostics/310304_024/2025-09-22.json, V3.92.0
            (215339, 52526, 5159452),
            # diagnostics/320503_0555/2026-08-19.json, V2.90.0 - the series-2
            # unit whose controller page was read against this dump (#752).
            (410381, 83272, 2642397),
            # diagnostics/330715_0248/2024-07-11.json, V3.89.5
            (37327, 6597, 332291),
        ):
            hours = cooling_seconds / 3600
            heat_kwh = self._converted_value(SensorKey.COOLING_HEAT_AMOUNT, counts)
            input_kwh = self._converted_value(
                SensorKey.COOLING_ENERGY_INPUT, input_counts
            )
            assert 0.2 < heat_kwh / hours < 12.0
            # Scale-invariant, so it says nothing about the factor - it is here
            # to catch a pairing that stops being the same machine's counters.
            assert 1.0 < heat_kwh / input_kwh < 10.0


class TestAuxHeaterAmountScaling:
    """Parameters 1059 and 1140 count auxiliary-heater heat in 0.1 kWh units
    on a series-3 controller, so the Energy datatype they are registered with
    is the whole conversion there, and in 0.01 kWh units on a series-2 one,
    where the description supplies a further /10.

    The series-3 scale is pinned by physics rather than by upstream's unit
    note: energy divided by the aux heater's run time must equal its rated
    power (parameter 1025). The values below are real readings from user
    diagnostics in #625 - 37539 counts over 420.03 hours of ZWE1 run time on
    a unit whose rated element is 9.0 kW, giving 8.94 kW at 0.1 kWh per count
    and 0.89 kW if a further /10 is applied on top, as #490 did.

    The series-2 scale comes from #752, where an LD9 on V2.88.3 read 147140
    counts against 1471.4 kWh on the controller's own web page.
    """

    def _converted_value(
        self, sensor_key: SensorKey, raw_value: int, *, firmware_series: int = 3
    ) -> float:
        description, datatype = _energy_input_case(sensor_key)
        converted = datatype.from_heatpump(raw_value)
        group, sensor_id = description.luxtronik_key.split(".", 1)
        data = make_coordinator_data(**{group: {sensor_id: converted}})
        entity = _make_sensor(description, data, firmware_series=firmware_series)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_p1059_energy_scaling(self):
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059, 37539
        )
        assert value == 3753.9

    def test_p1140_energy_scaling(self):
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1140, 841
        )
        assert value == 84.1

    def test_implied_power_matches_rated_element(self):
        """Guards the whole chain - datatype plus description - rather than a
        magic number: 37539 counts over 420.03 ZWE1 hours must come out near
        the unit's rated 9.0 kW, which fails if either scaling step changes.
        """
        kwh = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059, 37539
        )
        assert 8.0 <= kwh / 420.03 <= 9.5

    def test_p1059_takes_a_further_tenth_on_series_2(self):
        """The reading from #752: 147140 counts is 1471.4 kWh on that LD9."""
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
            147140,
            firmware_series=2,
        )
        assert value == 1471.4

    def test_p1140_takes_a_further_tenth_on_series_2(self):
        """1140 follows 1059 by analogy - same element, same controller."""
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1140,
            8410,
            firmware_series=2,
        )
        assert value == 84.1

    def test_series_1_follows_series_2(self):
        """Assumed, not measured - no V1.x unit has ever been compared. A line
        that went 0.01 -> 0.01 -> 0.1 across generations is plausible; one that
        went 0.1 -> 0.01 -> 0.1 is not. The mapping states it outright so the
        assumption is visible rather than arriving through a fallback (#752).
        """
        description, _ = _energy_input_case(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059
        )
        assert description.factor_by_firmware_series is not None
        assert set(description.factor_by_firmware_series) == {1, 2, 3, 4}
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
            147140,
            firmware_series=1,
        )
        assert value == 1471.4

    def test_series_4_is_measured_at_the_series_3_scale(self):
        """The first series-4 unit (#782, an LD7 on V4.81.3) read 15798 counts
        against 1579.8 kWh on its display, over 634807 s of ZWE1 run time on
        a 9.0 kW element (P1025 = 90): 8.96 kW at 0.1 kWh per count. The
        fallback would give the same number, but the mapping states the
        measurement rather than leaving it to the fallback.
        """
        description, _ = _energy_input_case(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059
        )
        assert description.factor_by_firmware_series is not None
        assert description.factor_by_firmware_series.get(4) == 1
        kwh = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
            15798,
            firmware_series=4,
        )
        assert kwh == 1579.8
        assert 8.5 <= kwh / (634807 / 3600) <= 9.5

    def test_series_3_is_unaffected_by_the_series_2_rule(self):
        """The same register on a series-3 unit keeps the measured /10."""
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
            147140,
            firmware_series=3,
        )
        assert value == 14714.0

    def test_unknown_series_keeps_the_series_3_scale(self):
        """firmware_series is 0 when the version could not be read or parsed.
        That is not in the mapping, so the entity falls back to the
        description's own factor - deliberately the series-3 scale, which is
        what the integration applied before the split existed, so an
        unidentifiable controller keeps reading what it always read.
        """
        value = self._converted_value(
            SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
            147140,
            firmware_series=0,
        )
        assert value == 14714.0


class TestCompressor2HeatAmounts:
    """Parameters 1015-1018 are compressor 2's copy of the 852/854/878/879
    counter family on a twin (master/slave) unit, in the same 0.01 kWh units.

    The raw values are from the #782 LD7 (V4.81.3), photographed on the
    controller's Wärmemenge page 2 at the time of the dump. The display drops
    the last digit rather than rounding: 10802976 counts showed as 108029.7.
    """

    TWIN_KEYS = (
        SensorKey.HEAT_AMOUNT_HEATING_COMPRESSOR_2,
        SensorKey.DHW_HEAT_AMOUNT_COMPRESSOR_2,
        SensorKey.POOL_HEAT_AMOUNT_COMPRESSOR_2,
        SensorKey.HEAT_AMOUNT_COUNTER_COMPRESSOR_2,
    )

    def _converted_value(self, sensor_key: SensorKey, raw_value: int) -> float:
        description, datatype = _energy_input_case(sensor_key)
        converted = datatype.from_heatpump(raw_value)
        group, sensor_id = description.luxtronik_key.split(".", 1)
        data = make_coordinator_data(**{group: {sensor_id: converted}})
        entity = _make_sensor(description, data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_heating_scaling(self):
        value = self._converted_value(
            SensorKey.HEAT_AMOUNT_HEATING_COMPRESSOR_2, 10802976
        )
        assert value == 108029.76

    def test_dhw_scaling(self):
        value = self._converted_value(SensorKey.DHW_HEAT_AMOUNT_COMPRESSOR_2, 6194614)
        assert value == 61946.14

    def test_counter_scaling(self):
        """1018 is the "seit" counter, the display's 155282.6 kWh."""
        value = self._converted_value(
            SensorKey.HEAT_AMOUNT_COUNTER_COMPRESSOR_2, 15528261
        )
        assert value == 155282.61

    def test_twin_counters_gated_on_the_twin_flag(self):
        """Every non-twin unit returns 1015-1018 reading 0, so only P1010
        can tell a twin apart - and the gate must decide existence, not just
        enabled-by-default, so it is `entity_active_*` rather than
        `visibility` (#815).
        """
        for key in (
            SensorKey.HEAT_AMOUNT_HEATING_COMPRESSOR_2,
            SensorKey.DHW_HEAT_AMOUNT_COMPRESSOR_2,
            SensorKey.HEAT_AMOUNT_COUNTER_COMPRESSOR_2,
        ):
            description = next(d for d in SENSORS if d.key == key)
            assert description.exists_when == ((LP.P1010_IS_TWIN, "!= 0"),), key

    def test_twin_flag_decodes_from_the_wire(self):
        """The gate tests inject True/False; this pins that the raw 0/1 the
        controller sends is what becomes them, so the gate is exercised
        through the real datatype rather than only through injected values.
        """
        datatype = parameters_to_add_update[1010]
        assert datatype.name == "ID_Einst_isTwin"
        assert datatype.from_heatpump(1) is True
        assert datatype.from_heatpump(0) is False

    def test_energy_dashboard_ready(self):
        for key in self.TWIN_KEYS:
            description = next(d for d in SENSORS if d.key == key)
            assert description.device_class == SensorDeviceClass.ENERGY
            assert description.native_unit_of_measurement == "kWh"

    def test_pool_counter_needs_a_pool(self):
        """Like calculation 153, it judges its own register: a twin without a
        pool reads 0 on 1017, and so does every single unit, so this one gate
        covers both.
        """
        description = next(
            d for d in SENSORS if d.key == SensorKey.POOL_HEAT_AMOUNT_COMPRESSOR_2
        )
        assert description.exists_when == ((description.luxtronik_key, "!= 0.0"),)


class TestPumpPwmSensors:
    """The two pump PWM registers requested in discussion #510: calc 183
    (ID_WEB_HZIO_PWM) and calc 241 (HUP_PWM). Both are typed Percent2 in the
    pinned library, a pass-through.

    The firmware (V3.89.3 `collectCurrentValues`) fills 183 from the HZIO
    board, and overwrites it from the MAX-IO board when one is fitted, which
    then also fills 241. The two boards count differently: MAX-IO in percent
    (MSW brine units, 241 non-zero), HZIO in tenths of a percent (241 reads
    0). HZIO runs the air units (473 and 381 on two LD9Vs, 708 on a V3.89.5
    air unit, 309 on an LP5V whose display showed 30.9 %, #910) and the newer
    brine models (608 on an SP6V whose display showed 61.2 %, #965). So
    `pump_pwm` is three descriptions with exclusive gates, in the order
    of `_KINDS`. Series 4 computes it the
    same way; series 1 and 2 never write it and get none.
    """

    _KINDS = ("air", "newer_brine", "max_io")

    @classmethod
    def _pump_pwm(cls, kind: str) -> LuxtronikSensorDescription:
        descriptions = [d for d in SENSORS if d.key == SensorKey.PUMP_PWM]
        return dict(zip(cls._KINDS, descriptions, strict=True))[kind]

    def _value(self, raw, *, kind, firmware_series):
        description = self._pump_pwm(kind)
        data = make_coordinator_data(calculations={"ID_WEB_HZIO_PWM": raw})
        entity = _make_sensor(description, data, firmware_series=firmware_series)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_hzio_units_name_it_the_heating_pump(self):
        """On a MAX-IO unit C0183 is the brine pump (named so in de/nl), on an
        HZIO unit the heating pump - "Heizungspumpe" on the LP5V's display
        (#910). The unique ID still comes from `key`, so the name changes
        and the registry entry does not."""
        assert [self._pump_pwm(kind).translation_key_name for kind in self._KINDS] == [
            "heating_pump_pwm",
            "heating_pump_pwm",
            None,
        ]

    def test_pwm_sensors_are_percentages(self):
        """The heating pump's start enabled: a user missed it (#965)."""
        hup_inverter, hup_fixed_speed = (
            d for d in SENSORS if d.key == SensorKey.CIRCULATION_PUMP_PWM
        )
        for description, enabled in (
            (self._pump_pwm("air"), True),
            (self._pump_pwm("newer_brine"), True),
            (self._pump_pwm("max_io"), False),
            (hup_inverter, True),
            (hup_fixed_speed, False),
        ):
            assert description.native_unit_of_measurement == PERCENTAGE
            assert description.state_class == SensorStateClass.MEASUREMENT
            assert description.entity_registry_enabled_default is enabled
            assert description.device_key == DeviceKey.heatpump

    @pytest.mark.parametrize(
        ("kind", "raw", "expected"),
        [
            pytest.param("air", 309, 30.9, id="LP5V"),
            pytest.param("newer_brine", 608, 60.8, id="SP6V"),
        ],
    )
    def test_series_3_hzio_unit_reads_tenths(self, kind, raw, expected):
        """The displays showed 30.9 % (#910) and, a little later, 61.2 % (#965)."""
        assert self._value(raw, kind=kind, firmware_series=3) == pytest.approx(expected)

    def test_brine_unit_reads_percent(self):
        """MSW2-9S (V3.92.3): 50, with 241 reading 50 as well."""
        assert self._value(50, kind="max_io", firmware_series=3) == 50

    def test_circulation_pump_pwm_is_the_raw_register(self):
        """46 % on #510's HUP."""
        _assert_raw_converts_to(SensorKey.CIRCULATION_PUMP_PWM, 46, 46)

    def test_pwm_sensors_read_the_expected_registers(self):
        hup = next(d for d in SENSORS if d.key == SensorKey.CIRCULATION_PUMP_PWM)
        for kind in self._KINDS:
            assert self._pump_pwm(kind).luxtronik_key == (
                "calculations.ID_WEB_HZIO_PWM"
            )
        assert hup.luxtronik_key == "calculations.HUP_PWM"


# ===========================================================================
# LuxtronikRoomThermostatTypeSensor
# ===========================================================================


def _make_room_thermostat_type_sensor(thermostat_type):
    """Build the sensor over a coordinator reporting `thermostat_type`.

    The value is the coordinator's *derived* type (RBE vs RBE Plus needs the
    RBE firmware version too), so the coordinator property is what is mocked,
    not the register.
    """
    coord = _mock_coordinator()
    coord.room_thermostat_type = thermostat_type
    description = SENSORS_ROOM_THERMOSTAT_TYPE[0]
    entity = LuxtronikRoomThermostatTypeSensor(
        MagicMock(), _mock_entry(), coord, description, description.device_key
    )
    _patch_entity(entity)
    entity._handle_coordinator_update()
    return entity


class TestRoomThermostatTypeSensor:
    """A diagnostic showing which room unit the controller has detected -
    the reason a climate card has no current temperature, or why its target
    is a heating-curve offset rather than a room setpoint (ADVANCED_FEATURES).
    """

    def test_description(self):
        assert len(SENSORS_ROOM_THERMOSTAT_TYPE) == 1
        description = SENSORS_ROOM_THERMOSTAT_TYPE[0]
        assert description.key == SensorKey.ROOM_THERMOSTAT_TYPE
        assert description.luxtronik_key == "parameters.ID_Einst_RFVEinb_akt"
        assert description.device_key == DeviceKey.heating
        assert description.entity_category == EntityCategory.DIAGNOSTIC
        assert description.device_class == SensorDeviceClass.ENUM
        assert description.options == [e.name for e in LuxRoomThermostatType]
        # This entity exists to explain why the P0033-gated ones are
        # missing, so it must not share their gate.
        assert description.exists_when == ()

    @pytest.mark.parametrize("thermostat_type", list(LuxRoomThermostatType))
    def test_reports_the_derived_type_name(self, thermostat_type):
        entity = _make_room_thermostat_type_sensor(thermostat_type)
        assert entity.native_value == thermostat_type.name

    def test_unknown_when_type_is_undetermined(self):
        entity = _make_room_thermostat_type_sensor(None)
        assert entity.native_value is None

    def test_unrecognised_code_is_unknown_and_logged(self):
        """A code the enum lacks cannot be an ENUM option; surface it in the
        log so the next controller generation gets added from an issue."""
        with patch("custom_components.luxtronik2.sensor.LOGGER") as mock_logger:
            entity = _make_room_thermostat_type_sensor(99)
        assert entity.native_value is None
        mock_logger.warning.assert_called_once()
        assert 99 in mock_logger.warning.call_args.args

    def test_unrecognised_code_is_logged_once_per_entity(self):
        with patch("custom_components.luxtronik2.sensor.LOGGER") as mock_logger:
            entity = _make_room_thermostat_type_sensor(99)
            entity._handle_coordinator_update()
            entity._handle_coordinator_update()
        assert mock_logger.warning.call_count == 1


class TestDhwTargetControllerSensor:
    """C0018 `ID_WEB_Einst_BWS_akt` as the controller's own DHW target (#850).

    On series 3 from minor 90.1 the register reads min(P0002, P0105) plus any
    Smart Grid / PV raise: twelve of thirteen divergent value combinations in
    the corpus fit exactly, the thirteenth carries an offset, and on that unit
    the tank climbed past P0105 towards C0018. On series 1 and 2 it reads the
    applied P0002 plus that raise, at 90.1 too (series 2 tested on V2.90.1,
    2026-12-02; series 1 is the same build, untested). Both are, per the
    firmware analysis, the target the compressor works towards, so the sensor
    exists on every series from 90.1. Below 90.1 it is not exposed. See
    DHW_TARGET_REGISTERS.md.
    """

    @staticmethod
    def _description() -> LuxtronikSensorDescription:
        return next(
            d for d in SENSORS if d.key == SensorKey.DHW_TARGET_TEMPERATURE_CONTROLLER
        )

    @staticmethod
    def _coord_on_firmware(version: str) -> LuxtronikCoordinator:
        return make_coordinator(calculations={"ID_WEB_SoftStand": version})

    def test_reads_calculation_18_on_the_dhw_device(self):
        description = self._description()
        assert description.luxtronik_key == LC.C0018_DHW_TARGET_TEMPERATURE_CONTROLLER
        assert description.device_key == DeviceKey.domestic_water
        assert description.device_class == SensorDeviceClass.TEMPERATURE
        assert description.native_unit_of_measurement == UnitOfTemperature.CELSIUS
        assert description.state_class == SensorStateClass.MEASUREMENT

    @pytest.mark.parametrize(
        ("firmware", "exists"),
        [
            ("V1.73", False),
            ("V1.88.3", False),
            ("V1.90.0", False),  # the #785 unit
            ("V2.90.0", False),
            ("V3.88.0", False),
            ("V3.90.0", False),
            ("V1.90.1", True),  # same build as V2.90.1; not tested
            ("V2.90.1", True),  # C0018 = applied P0002 (write test 2026-12-02)
            ("V3.90.1", True),
            ("V3.92.1", True),
            ("V3.92.3", True),  # the #850 reporter
            ("V4.81.3", False),  # series 4, minor 81: behaviour unknown
        ],
    )
    def test_exists_only_from_minor_90_1(self, firmware, exists):
        coord = self._coord_on_firmware(firmware)
        assert gating.firmware_incompatible(coord, self._description()) is not exists

    def test_value_is_celsius_tenths(self):
        """55.0 C in the #850 reporter's dump."""
        _assert_raw_converts_to(SensorKey.DHW_TARGET_TEMPERATURE_CONTROLLER, 550, 55.0)


# ===========================================================================
# Compressor frequency: rpm on air inverters, Hz on MSW brine units (#863)
# ===========================================================================


def _compressor_frequency_description() -> LuxtronikSensorDescription:
    return next(d for d in SENSORS if d.key == SensorKey.PUMP_FREQUENCY)


class TestCompressorFrequency:
    """C0231 holds the compressor speed in rpm on air-source inverters (LW
    SEC 2, LP16V, ...) and in Hz on Alpha Innotec MSW brine inverters. The
    controller's own min/max registers (C0237/C0238) are in rps on both:
    on the rpm units the minimum x 60 is exactly the target speed in C0236
    (22 x 60 = 1320 on an LP16V, 23 x 60 = 1380 on a type-None V3.88 unit).
    The two ranges never meet - Hz stays at or below ~120, rpm starts at
    ~1300 - so the sensor normalises every reading to Hz (#863).
    """

    @staticmethod
    def _value(raw):
        data = make_coordinator_data(calculations={"ID_WEB_Freq_VD": raw})
        entity = _make_sensor(_compressor_frequency_description(), data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_rpm_reading_is_converted_to_hz(self):
        """LP16V (#850 dump): 1301 rpm, running near its 22 rps minimum."""
        assert self._value(1301) == 21.7

    def test_rpm_reading_at_maximum(self):
        """LW SEC 2: 2794 rpm."""
        assert self._value(2794) == 46.6

    def test_hz_reading_is_unchanged(self):
        """MSW4-16 / MSW2-9S read 20-40 directly in Hz."""
        assert self._value(35) == 35.0
        assert self._value(120) == 120.0

    def test_stopped_compressor_reads_zero(self):
        assert self._value(0) == 0.0

    def test_missing_register_reads_none(self):
        assert self._value(None) is None

    def test_description_stays_a_frequency_in_hz(self):
        """Converting rather than switching units keeps one unit per entity,
        so long-term statistics are not split."""
        description = _compressor_frequency_description()
        assert description.device_class == SensorDeviceClass.FREQUENCY
        assert description.native_unit_of_measurement == "Hz"
        assert description.rpm_above is not None
        assert 120 < description.rpm_above < 1300

    def test_exists_and_is_enabled_on_non_air_inverters(self):
        """C0238 (maximum compressor frequency) is 0 on every fixed-speed unit
        in the corpus and stays set while an inverter is idle; P0975 reads 0
        on every brine inverter and 2 on every air one, which gets the rpm
        sensor instead. Where the entity exists it is enabled."""
        description = _compressor_frequency_description()
        assert description.entity_registry_enabled_default is True
        assert description.exists_when == (
            (LC.C0238_COMPRESSOR_FREQUENCY_MAX, "> 0"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "!= 2"),
        )


def _compressor_speed_description() -> LuxtronikSensorDescription:
    return next(d for d in SENSORS if d.key == SensorKey.COMPRESSOR_SPEED)


class TestCompressorSpeed:
    """The same C0231 register as air-source inverters report it: rpm, the
    unit their own display shows ("Freq. aktuell 1382 RPM", #863). The gate
    decides the unit, so the reading is passed through unconverted."""

    @staticmethod
    def _value(raw):
        data = make_coordinator_data(calculations={"ID_WEB_Freq_VD": raw})
        entity = _make_sensor(_compressor_speed_description(), data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_rpm_reading_is_unchanged(self):
        """LD9V (#863 dump): 1383 rpm at its 23 rps minimum."""
        assert self._value(1383) == 1383.0

    def test_low_reading_on_a_start_ramp_is_not_taken_for_hz(self):
        """A transient 150 rpm must not show as a 9000 rpm spike."""
        assert self._value(150) == 150.0

    def test_stopped_compressor_reads_zero(self):
        assert self._value(0) == 0.0

    def test_missing_register_reads_none(self):
        assert self._value(None) is None

    def test_description_reads_the_frequency_register_in_rpm(self):
        description = _compressor_speed_description()
        frequency = _compressor_frequency_description()
        assert description.luxtronik_key == frequency.luxtronik_key
        assert description.rpm_above is None
        assert description.device_class is None
        assert description.native_unit_of_measurement == "rpm"
        assert description.native_precision == 0

    def test_exists_and_is_enabled_on_air_inverters_only(self):
        """Known air inverter models by model code, so an idle start still
        creates it (#881); the LW SEC and LW V4 when C0238 marks an inverter and
        P0975 reads 2, as on every air inverter. A pump gets either this
        sensor or the frequency one, never both, so it is enabled by default."""
        by_model, fallback = (d for d in SENSORS if d.key == SensorKey.COMPRESSOR_SPEED)
        models = AIR_INVERTER_MODELS
        for description in (by_model, fallback):
            assert description.entity_registry_enabled_default is True
            assert description.luxtronik_key == LC.C0231_PUMP_FREQUENCY
            assert description.native_unit_of_measurement == "rpm"
        assert by_model.exists_when == (
            (LC.C0078_MODEL_CODE, f"in {models}"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),
        )
        assert fallback.exists_when == (
            (LC.C0078_MODEL_CODE, f"in {OTHER_AIR_INVERTER_MODELS}"),
            (LC.C0238_COMPRESSOR_FREQUENCY_MAX, "> 0"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),
        )


def _defrost_demand_description() -> LuxtronikSensorDescription:
    return next(d for d in SENSORS if d.key == SensorKey.DEFROST_DEMAND)


class TestDefrostDemand:
    """C0141 ID_WEB_Time_AbtIn counts down from 3 h to the next defrost on a
    series-3 air unit. The web interface shows it as a "defrost demand"
    percentage rising to 100 % as the countdown reaches 0 (#882)."""

    @staticmethod
    def _value(raw):
        data = make_coordinator_data(calculations={"ID_WEB_Time_AbtIn": raw})
        entity = _make_sensor(_defrost_demand_description(), data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_full_countdown_is_no_demand(self):
        """10800 s is where it idles on every series-3 air unit in the corpus."""
        assert self._value(10800) == 0

    def test_countdown_at_zero_is_full_demand(self):
        assert self._value(0) == 100

    def test_part_way_through(self):
        assert self._value(5400) == 50
        assert self._value(2700) == 75

    def test_rounds_to_whole_percent(self):
        assert self._value(10000) == 7

    def test_reading_beyond_the_span_clamps_to_zero(self):
        assert self._value(12000) == 0

    def test_missing_register_reads_none(self):
        assert self._value(None) is None

    def test_description(self):
        description = _defrost_demand_description()
        assert description.luxtronik_key == LC.C0141_TIMER_DEFROST
        assert description.countdown_percent_of == 10800
        assert description.native_unit_of_measurement == PERCENTAGE
        assert description.state_class == SensorStateClass.MEASUREMENT
        assert description.native_precision == 0

    def test_no_description_sets_both_countdown_and_factor(self):
        """`countdown_percent_of` replaces `factor`; setting both would drop
        the factor silently."""
        assert not [
            d.key
            for d in SENSORS
            if d.countdown_percent_of is not None
            and (d.factor is not None or d.factor_by_firmware_series is not None)
        ]

    def test_remaining_time_attribute(self):
        """The countdown itself, as h:mm. It changes every poll, so it is
        kept out of the recorder."""
        (remaining,) = _defrost_demand_description().extra_attributes
        assert remaining.key == SA.REMAINING_TIME
        assert remaining.luxtronik_key == LC.C0141_TIMER_DEFROST
        assert remaining.format == SensorAttrFormat.HOUR_MINUTE
        assert SA.REMAINING_TIME in LuxtronikSensorEntity._unrecorded_attributes

    def test_exists_on_series_3_air_inverters_only(self):
        """The 3 h span is only known there: series-1 LWC/L2A idle at 2700."""
        description = _defrost_demand_description()
        assert description.firmware_series == (3,)
        assert description.exists_when == (
            (LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),
        )


def _fan_descriptions() -> list[LuxtronikSensorDescription]:
    return [d for d in SENSORS if d.luxtronik_key == LC.C0184_FAN_SPEED]


def _fan_rpm_descriptions(*, enabled: bool) -> list[LuxtronikSensorDescription]:
    return [
        d
        for d in _fan_descriptions()
        if d.key == SensorKey.FAN_SPEED
        and (d.entity_registry_enabled_default is not False) is enabled
    ]


def _fan_rpm(*, enabled: bool) -> LuxtronikSensorDescription:
    return _fan_rpm_descriptions(enabled=enabled)[0]


def _fan_control_signal() -> LuxtronikSensorDescription:
    return next(d for d in SENSORS if d.key == SensorKey.FAN_CONTROL_SIGNAL)


class TestFanSpeed:
    """C0184 ID_WEB_HZIO_VEN, the heat-source fan of an air unit (#874). The
    library types it rpm, but the LD9V reports its fan's control signal in
    0.1 V, so the model decides. Which unit gets which is tested in
    test_coordinator; here only the declarations."""

    def test_there_are_four_fan_descriptions(self):
        assert len(_fan_descriptions()) == 4

    @pytest.mark.parametrize("enabled", [True, False])
    def test_rpm_without_conversion(self, enabled):
        for description in _fan_rpm_descriptions(enabled=enabled):
            assert description.state_class == SensorStateClass.MEASUREMENT
            assert description.rpm_above is None
            assert description.factor is None
            assert description.device_class is None
            assert description.native_unit_of_measurement == "rpm"
            assert description.native_precision == 0

    def test_confirmed_models_are_enabled(self):
        """rpm confirmed on the display of an LP11V (taken for its LP*V
        siblings), an LW SEC 2 and an LW 8 (taken for its LW 12 sibling)."""
        assert _fan_rpm(enabled=True).exists_when == (
            (
                LC.C0078_MODEL_CODE,
                "in 81,82,85,87,88,89,90,LW 8,LW 12,LW SEC 2,LP5V,LP8V,LP11V,LP16V",
            ),
        )

    def test_other_air_inverters_start_disabled(self):
        """Listed air inverters by model alone, so an idle start (C0238 = 0)
        still creates it (#913); the LW SEC and LW V4 when C0238 marks an
        inverter and P0975 an air source."""
        listed, other = _fan_rpm_descriptions(enabled=False)
        for description in (listed, other):
            assert description.entity_registry_enabled_default is False
        assert listed.exists_when == (
            (LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),
            (
                LC.C0078_MODEL_CODE,
                "not_in 81,82,85,87,88,89,90,LW 8,LW 12,LW SEC 2,LP5V,LP8V,LP11V,LP16V,77,LD9V",
            ),
        )
        assert other.exists_when == (
            (LC.C0078_MODEL_CODE, f"in {OTHER_AIR_INVERTER_MODELS}"),
            (LC.C0238_COMPRESSOR_FREQUENCY_MAX, "> 0"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),
        )


class TestFanControlSignal:
    """The LD9V shows its fan as a 2-10 V control output: 0.5 V idle or
    defrosting, 5.9 V and up while running (#863), read as 5 and 59."""

    @staticmethod
    def _value(raw):
        data = make_coordinator_data(calculations={"ID_WEB_HZIO_VEN": raw})
        entity = _make_sensor(_fan_control_signal(), data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_running_reading_is_volts(self):
        assert self._value(59) == pytest.approx(5.9)

    def test_idle_reading_is_volts(self):
        assert self._value(5) == pytest.approx(0.5)

    def test_description(self):
        description = _fan_control_signal()
        assert description.device_class == SensorDeviceClass.VOLTAGE
        assert description.native_unit_of_measurement == "V"
        assert description.native_precision == 1
        assert description.entity_registry_enabled_default is False
        assert description.exists_when == ((LC.C0078_MODEL_CODE, "in 77,LD9V"),)


class TestRefrigerantCircuitSensors:
    """Calculations 189, 232, 233, 236, 249 and 250 on air inverters (#910).
    The firmware (V3.89.3 `collectCurrentValues`) fills them from TVL_Soll,
    LIN_Temperatur_ND / _HD, the compressor speed target and
    LIN_Temperatur_TFL1 / _TFL2. Raw values from an LP5V (V3.92.3)."""

    @staticmethod
    def _value(key, calculations):
        description = next(d for d in SENSORS if d.key == key)
        data = make_coordinator_data(calculations=calculations)
        entity = _make_sensor(description, data)
        entity._handle_coordinator_update(data)
        return entity._attr_native_value

    def test_compressor_speed_target_is_rpm(self):
        """1920 rpm, the display's "Frequenz Soll"."""
        assert (
            self._value(
                SensorKey.COMPRESSOR_SPEED_TARGET, {"ID_WEB_Freq_VD_Soll": 1920}
            )
            == 1920
        )

    @pytest.mark.parametrize(
        ("key", "name", "raw", "expected"),
        [
            # 2.72 bar(g) low pressure, R290 saturates at about -8 C.
            (SensorKey.EVAPORATION_TEMPERATURE, "Vapourisation_Temperature", -79, -7.9),
            # 10.75 bar(g) high pressure, R290 at about 34 C.
            (SensorKey.CONDENSATION_TEMPERATURE, "Liquefaction_Temperature", 341, 34.1),
            # Display: TFL1 30.0 C, TFL2 31.1 C a minute apart.
            (SensorKey.LIQUID_LINE_TEMPERATURE_1, "LIN_Temperatur_TFL1", 301, 30.1),
            (SensorKey.LIQUID_LINE_TEMPERATURE_2, "LIN_Temperatur_TFL2", 312, 31.2),
        ],
    )
    def test_temperatures_are_tenths(self, key, name, raw, expected):
        assert self._value(key, {name: raw}) == pytest.approx(expected)

    def test_flow_in_target_is_already_celsius(self):
        """The library's Celsius datatype divides by ten itself."""
        assert self._value(
            SensorKey.FLOW_IN_TEMPERATURE_TARGET, {"ID_WEB_SEC_TVL_Soll": 32.3}
        ) == pytest.approx(32.3)

    def test_descriptions(self):
        for key in (
            SensorKey.EVAPORATION_TEMPERATURE,
            SensorKey.CONDENSATION_TEMPERATURE,
            SensorKey.LIQUID_LINE_TEMPERATURE_1,
            SensorKey.LIQUID_LINE_TEMPERATURE_2,
            SensorKey.FLOW_IN_TEMPERATURE_TARGET,
        ):
            description = next(d for d in SENSORS if d.key == key)
            assert description.device_class == SensorDeviceClass.TEMPERATURE, key
            assert description.native_unit_of_measurement == UnitOfTemperature.CELSIUS
            assert description.native_precision == 1, key
        speed = next(d for d in SENSORS if d.key == SensorKey.COMPRESSOR_SPEED_TARGET)
        assert speed.native_unit_of_measurement == "rpm"
        assert speed.native_precision == 0


def test_stale_calculations_keep_the_evu_window():
    """A glitch is not an end of the EVU window it may fall in (#906).

    Feeding the tracker "no state" would drop a window in progress; only a
    real outage does that.
    """
    entity = _make_status_sensor()
    entity.coordinator.last_update_success = True
    entity._evu_tracker = MagicMock()
    entity._evu_tracker.get_attributes.return_value = {}
    entity.coordinator.data.stale_blocks = frozenset({"calculations"})

    entity._handle_coordinator_update()

    entity._evu_tracker.update.assert_not_called()


def test_only_resettable_counters_are_total_increasing():
    """Lifetime counters are TOTAL, so a drop counts as a drop and a brief
    false reading cancels out; TOTAL_INCREASING would book a large drop as a
    new meter and re-add the whole value (#862). Only the "since" totals,
    which the user can zero on the controller, keep TOTAL_INCREASING.
    """
    every = [
        d
        for descriptions in (
            SENSORS_STATUS,
            SENSORS_ROOM_THERMOSTAT_TYPE,
            SENSORS_INDEX,
            SENSORS,
            SENSORS_SOURCE_FLOW_ESTIMATE,
            SENSORS_COP,
            SENSORS_SCOP,
            SENSORS_SUM,
        )
        for d in descriptions
    ]
    increasing = {
        d.key for d in every if d.state_class == SensorStateClass.TOTAL_INCREASING
    }
    assert increasing == {
        SensorKey.HEAT_AMOUNT_COUNTER,
        SensorKey.HEAT_AMOUNT_COUNTER_COMPRESSOR_2,
    }
    totals = [d for d in every if d.state_class == SensorStateClass.TOTAL]
    assert len(totals) == 27
