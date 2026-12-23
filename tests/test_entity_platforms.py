"""Tests for entity platform setup and entity behaviour."""

from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.climate import (
    PRESET_AWAY,
    PRESET_BOOST,
    PRESET_COMFORT,
    PRESET_NONE,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TIMEOUT, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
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
    LuxCalculation as LC,
    LuxMode,
    LuxOperationMode,
    LuxParameter as LP,
    SensorKey as SK,
)
from custom_components.luxtronik2.model import (
    LuxtronikBinarySensorEntityDescription,
    LuxtronikClimateDescription,
    LuxtronikDateEntityDescription,
    LuxtronikNumberDescription,
    LuxtronikSelectEntityDescription,
    LuxtronikSensorDescription,
    LuxtronikSwitchDescription,
    LuxtronikWaterHeaterDescription,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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


def _mock_coordinator(data=None, *, last_update_success: bool = True):
    if data is None:
        data = make_coordinator_data()
    coord = MagicMock()
    coord.data = data
    coord.last_update_success = last_update_success
    coord.entity_active.return_value = True
    coord.get_device.return_value = MagicMock()
    coord.async_write = AsyncMock(return_value=data)
    return coord


def _patch_entity_hass(entity):
    """Patch entity so _handle_coordinator_update doesn't require real HA."""
    entity.hass = MagicMock()
    entity.hass.config.time_zone = "UTC"
    entity.async_write_ha_state = MagicMock()
    entity.async_schedule_update_ha_state = MagicMock()


# ===========================================================================
# async_setup_entry — switch
# ===========================================================================


class TestSwitchAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_skips_when_no_update_success(self):
        from custom_components.luxtronik2.switch import async_setup_entry

        coord = _mock_coordinator(last_update_success=False)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        await async_setup_entry(MagicMock(), entry, add)
        assert [e for c in add.call_args_list for e in c.args[0]] == []

    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.switch import async_setup_entry

        data = make_coordinator_data(
            parameters={
                "ID_Einst_Fernwartung_akt": 0,
                "ID_Einst_Effizienzpumpe_akt": 0,
                "ID_Einst_Popt_akt": 0,
                "ID_Einst_P155_PumpHeatCtrl_akt": 0,
                "ID_Einst_Heizgrenze_Sollwert_akt": 1,
            }
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        # At least one entity should be added (from predefined SWITCHES)
        add.assert_called_once()
        entities = add.call_args[0][0]
        assert len(entities) > 0

    async def _setup_evu2(self, model, smart_grid="plus_minus"):
        from custom_components.luxtronik2.switch import (
            LuxtronikEvu2ManualSwitch,
            async_setup_entry,
        )

        parameters = {} if smart_grid is None else {"ID_Einst_SmartGrid": smart_grid}
        data = make_coordinator_data(
            parameters=parameters,
            calculations={"ID_WEB_Code_WP_akt": model},
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        return [
            e for e in add.call_args[0][0] if isinstance(e, LuxtronikEvu2ManualSwitch)
        ]

    @pytest.mark.asyncio
    async def test_adds_manual_evu2_switch_on_listed_model(self):
        """#500: an MSW2-9S never reports its SG2 contact."""
        switches = await self._setup_evu2("MSW2-9S")
        assert len(switches) == 1
        assert switches[0].entity_description.entity_registry_enabled_default is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("smart_grid", ["off", 0])
    async def test_no_manual_evu2_switch_with_smart_grid_off(self, smart_grid):
        """Like the SG offset numbers: it appears after a reload once SG is on."""
        assert await self._setup_evu2("MSW2-9S", smart_grid=smart_grid) == []

    @pytest.mark.asyncio
    async def test_no_manual_evu2_switch_on_other_models(self):
        assert await self._setup_evu2("MSW4-16") == []

    @pytest.mark.asyncio
    async def test_no_manual_evu2_switch_without_smart_grid_register(self):
        assert await self._setup_evu2("MSW2-9S", smart_grid=None) == []


class TestLuxtronikEvu2ManualSwitch:
    """HA-side stand-in for the SG2 contact on units that do not report it (#500)."""

    def _make(self, evu2_manual=False):
        from custom_components.luxtronik2.switch import LuxtronikEvu2ManualSwitch
        from custom_components.luxtronik2.switch_entities_predefined import (
            EVU2_MANUAL_SWITCH,
        )

        data = make_coordinator_data()
        data.evu2_manual = evu2_manual
        coord = _mock_coordinator(data)
        coord.evu2_manual = evu2_manual
        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikEvu2ManualSwitch(
                MagicMock(),
                _mock_entry(),
                coord,
                EVU2_MANUAL_SWITCH,
                DeviceKey.heatpump,
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make()
        assert entity.entity_id == f"switch.{DOMAIN}_{SK.EVU2_MANUAL}"

    def test_stays_available_while_a_data_block_is_stale(self):
        """It holds no controller data: unavailable, it would drop an
        automation's toggle and could be stored as "unavailable" (#906)."""
        entity, coord = self._make()
        coord.last_update_success = True
        coord.data.stale_blocks = frozenset({"parameters", "calculations"})
        assert entity.available

    def test_state_follows_the_coordinator_setting(self):
        entity, coord = self._make(evu2_manual=True)
        entity._handle_coordinator_update()
        assert entity._attr_is_on is True

        coord.evu2_manual = False
        entity._handle_coordinator_update()
        assert entity._attr_is_on is False

    def test_keeps_showing_the_setting_while_smart_grid_is_off(self):
        """SG off stops the value being applied, not the setting itself.

        Showing off here would get stored as the last state on the next
        reload, and the setting would be lost when SG is turned back on.
        """
        entity, coord = self._make(evu2_manual=True)
        coord.data.evu2_manual = None  # what _apply_evu2_manual leaves with SG off
        entity._handle_coordinator_update()
        assert entity._attr_is_on is True

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make(evu2_manual=True)
        coord.data = None
        entity._handle_coordinator_update(None)
        entity.async_write_ha_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_turn_on_sets_the_coordinator_value_and_writes_nothing(self):
        """There is no register behind this switch - nothing goes to the pump."""
        entity, coord = self._make()
        await entity.async_turn_on()
        coord.set_evu2_manual.assert_called_once_with(True)
        coord.async_write.assert_not_called()

    @pytest.mark.asyncio
    async def test_turn_off(self):
        entity, coord = self._make()
        await entity.async_turn_off()
        coord.set_evu2_manual.assert_called_once_with(False)


# ===========================================================================
# LuxtronikSwitchEntity
# ===========================================================================


class TestLuxtronikSwitchEntity:
    def _make_switch(self, param_key="ID_Einst_Fernwartung_akt", value=0):
        from custom_components.luxtronik2.switch import LuxtronikSwitchEntity

        data = make_coordinator_data(parameters={param_key: value})
        coord = _mock_coordinator(data)
        desc = LuxtronikSwitchDescription(
            key=SK.REMOTE_MAINTENANCE,
            luxtronik_key=LP.P0860_REMOTE_MAINTENANCE,
            on_state=1,
            off_state=0,
            device_key=DeviceKey.heatpump,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikSwitchEntity(
                MagicMock(), entry, coord, desc, DeviceKey.heatpump
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_switch()
        assert entity.entity_id == f"switch.{DOMAIN}_{SK.REMOTE_MAINTENANCE}"
        assert entity._attr_unique_id == entity.entity_id

    def test_handle_coordinator_update_on(self):
        entity, _ = self._make_switch(value=1)
        data = make_coordinator_data(parameters={"ID_Einst_Fernwartung_akt": 1})
        entity._handle_coordinator_update(data)
        assert entity._attr_is_on is True

    def test_handle_coordinator_update_off(self):
        entity, _ = self._make_switch(value=0)
        data = make_coordinator_data(parameters={"ID_Einst_Fernwartung_akt": 0})
        entity._handle_coordinator_update(data)
        assert entity._attr_is_on is False

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_switch()
        coord.data = None
        entity._handle_coordinator_update(None)
        # Should not crash

    @pytest.mark.asyncio
    async def test_turn_on(self):
        entity, coord = self._make_switch()
        await entity.async_turn_on()
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_turn_off(self):
        entity, coord = self._make_switch()
        await entity.async_turn_off()
        coord.async_write.assert_called_once()


# ===========================================================================
# async_setup_entry — binary_sensor
# ===========================================================================


class TestBinarySensorAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.binary_sensor import async_setup_entry

        data = make_coordinator_data(
            calculations={
                "ID_WEB_EVUin": 0,
                "ID_WEB_HZIO_EVU2": 1,
                "ID_WEB_LIN_VDH_Pumpe": False,
                "ID_WEB_VD1out": 0,
                "ID_WEB_HUPout": 0,
                "ID_WEB_FreigabKuehl": 0,
            }
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        add.assert_called_once()
        entities = add.call_args[0][0]
        assert len(entities) > 0


# ===========================================================================
# LuxtronikBinarySensorEntity
# ===========================================================================


class TestLuxtronikBinarySensorEntity:
    def _make_binary_sensor(self, calc_key="ID_WEB_FreigabKuehl", value=0):
        from custom_components.luxtronik2.binary_sensor import (
            LuxtronikBinarySensorEntity,
        )

        data = make_coordinator_data(calculations={calc_key: value})
        coord = _mock_coordinator(data)
        desc = LuxtronikBinarySensorEntityDescription(
            key=SK.EVU_UNLOCKED,
            luxtronik_key=LC.C0146_APPROVAL_COOLING,
            on_state=1,
            off_state=0,
            device_key=DeviceKey.heatpump,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikBinarySensorEntity(
                MagicMock(), entry, coord, desc, DeviceKey.heatpump
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_binary_sensor()
        assert entity.entity_id == f"binary_sensor.{DOMAIN}_{SK.EVU_UNLOCKED}"

    def test_handle_coordinator_update_on(self):
        entity, _ = self._make_binary_sensor(value=1)
        data = make_coordinator_data(calculations={"ID_WEB_FreigabKuehl": 1})
        entity._handle_coordinator_update(data)
        assert entity._attr_is_on is True

    def test_handle_coordinator_update_off(self):
        entity, _ = self._make_binary_sensor(value=0)
        data = make_coordinator_data(calculations={"ID_WEB_FreigabKuehl": 0})
        entity._handle_coordinator_update(data)
        assert entity._attr_is_on is False

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_binary_sensor()
        coord.data = None
        entity._handle_coordinator_update(None)

    def _make_evu2_sensor(self):
        from custom_components.luxtronik2.binary_sensor import (
            LuxtronikBinarySensorEntity,
        )

        desc = LuxtronikBinarySensorEntityDescription(
            key=SK.EVU2,
            luxtronik_key=LC.C0185_EVU2,
            device_key=DeviceKey.heatpump,
        )
        coord = _mock_coordinator(make_coordinator_data())
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikBinarySensorEntity(
                MagicMock(), entry, coord, desc, DeviceKey.heatpump
            )
        _patch_entity_hass(entity)
        return entity

    def _evu2_data(self, hzio_evu2=0, rfv=0.0, rfv_type=0, smart_grid=1):
        return make_coordinator_data(
            calculations={
                "ID_WEB_EVUin": True,
                "ID_WEB_HZIO_EVU2": hzio_evu2,
                "ID_WEB_Temperatur_RFV": rfv,
            },
            parameters={
                "ID_Einst_RFVEinb_akt": rfv_type,
                "ID_Einst_SmartGrid": smart_grid,
            },
        )

    @pytest.mark.parametrize(
        ("smart_grid", "translation_key"),
        [(None, "evu_unlocked"), (0, "evu_unlocked"), (1, "evu1_smart_grid")],
    )
    def test_evu_labels_depend_on_smart_grid(self, smart_grid, translation_key):
        """A plain EVU contact is released/locked, but as SG1 its effect depends
        on the mode and SG2, so only the contact itself is named (#669)."""
        from custom_components.luxtronik2.binary_sensor import (
            LuxtronikBinarySensorEntity,
        )

        desc = LuxtronikBinarySensorEntityDescription(
            key=SK.EVU_UNLOCKED,
            luxtronik_key=LC.C0031_EVU_UNLOCKED,
            device_key=DeviceKey.energy_management,
        )
        coord = _mock_coordinator(self._evu2_data(smart_grid=smart_grid))
        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikBinarySensorEntity(
                MagicMock(), _mock_entry(), coord, desc, DeviceKey.energy_management
            )

        assert entity.translation_key == translation_key
        assert entity.entity_id == f"binary_sensor.{DOMAIN}_{SK.EVU_UNLOCKED}"

    def test_evu2_follows_hzio_register(self):
        entity = self._make_evu2_sensor()
        entity._handle_coordinator_update(self._evu2_data(hzio_evu2=1))
        assert entity._attr_is_on is True
        entity._handle_coordinator_update(self._evu2_data(hzio_evu2=0))
        assert entity._attr_is_on is False

    def test_evu2_follows_rfv_sign_on_2_0_wiring(self):
        """Must agree with the SmartGrid status sensor on a 2.0 unit (#669)."""
        entity = self._make_evu2_sensor()
        entity._handle_coordinator_update(self._evu2_data(rfv=-5.0))
        assert entity._attr_is_on is True
        entity._handle_coordinator_update(self._evu2_data(rfv=5.0))
        assert entity._attr_is_on is False

    def test_evu2_ignores_a_configured_room_station(self):
        entity = self._make_evu2_sensor()
        entity._handle_coordinator_update(
            self._evu2_data(hzio_evu2=1, rfv=-5.0, rfv_type=4)
        )
        assert entity._attr_is_on is True

    def test_evu2_ignores_rfv_when_smart_grid_is_off(self):
        """The heuristic must not run on installs that never enabled SG."""
        entity = self._make_evu2_sensor()
        entity._handle_coordinator_update(
            self._evu2_data(hzio_evu2=0, rfv=-5.0, smart_grid=0)
        )
        assert entity._attr_is_on is False

    def test_evu2_mirrors_the_manual_input(self):
        """#500: shows what the status sensor uses, not calc 185's permanent 0."""
        entity = self._make_evu2_sensor()
        data = self._evu2_data(hzio_evu2=0)
        data.evu2_manual = True
        entity._handle_coordinator_update(data)
        assert entity._attr_is_on is True


# ===========================================================================
# async_setup_entry — number
# ===========================================================================


class TestNumberAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_skips_when_no_update_success(self):
        from custom_components.luxtronik2.number import async_setup_entry

        coord = _mock_coordinator(last_update_success=False)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        await async_setup_entry(MagicMock(), entry, add)
        assert [e for c in add.call_args_list for e in c.args[0]] == []

    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.number import async_setup_entry

        data = make_coordinator_data(
            parameters={
                "ID_Einst_BWS_akt": 50.0,
                "ID_Einst_HzMKE1_akt": 0,
                "ID_Einst_Kuhl_Frei_akt": 0,
                "ID_Sollwert_KuCft1_akt": 20.0,
                "ID_Einst_Heizgrenze_akt": 20.0,
            }
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        add.assert_called_once()
        entities = add.call_args[0][0]
        assert len(entities) > 0


class TestSmartGridOffsetEntities:
    """#765: the three Smart Grid offsets only exist while Smart Grid is on.

    `_mock_coordinator` forces `entity_active` True, so these use a real
    coordinator instead - the point is exactly what `entity_active` decides.
    """

    _KEYS = {
        SK.SMART_GRID_HEATING_REDUCTION,
        SK.SMART_GRID_HEATING_INCREASE,
        SK.SMART_GRID_DHW_INCREASE,
    }

    @staticmethod
    def _coordinator(smart_grid: int | str):
        from custom_components.luxtronik2.coordinator import LuxtronikCoordinator

        data = make_coordinator_data(
            parameters={
                "ID_Einst_SmartGrid": smart_grid,
                # A firmware-V3.90 unit takes the DHW target from
                # ID_Soll_BWS_akt, not ID_Einst_BWS_akt - it stands in here
                # for "an ordinary number entity, unaffected by the gate".
                "ID_Soll_BWS_akt": 50.0,
                "SMART_GRID_HEATING_REDUCTION": -2.0,
                "SMART_GRID_HEATING_INCREASE": 2.0,
                "SMART_GRID_DHW_INCREASE": 2.0,
            },
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Zaehler_BetrZeitHz": 100,
                "ID_WEB_Zaehler_BetrZeitBW": 100,
            },
        )
        client = MagicMock()
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=MagicMock(),
                client=client,
                config={CONF_HOST: "1.2.3.4", CONF_PORT: 8889},
            )
        coord.data = data
        coord.last_update_success = True
        coord.get_device = MagicMock(return_value=MagicMock())
        return coord

    async def _setup_keys(self, coord):
        from custom_components.luxtronik2.number import async_setup_entry

        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()
        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)
        return {e.entity_description.key for e in add.call_args[0][0]}

    @pytest.mark.asyncio
    async def test_created_when_smart_grid_is_on(self):
        keys = await self._setup_keys(self._coordinator(1))
        assert keys >= self._KEYS

    @pytest.mark.asyncio
    async def test_created_when_the_mode_reads_as_a_decoded_name(self):
        """A real unit reports the name, not the code.

        `SmartGridMode` decodes P1030, so `get_value` returns "plus_minus"
        rather than 1. Comparing that to 0 raised inside the entity
        constructor and aborted the setup of every number entity, not just
        the three gated ones. #773
        """
        keys = await self._setup_keys(self._coordinator("plus_minus"))
        assert keys >= self._KEYS
        assert SK.DHW_TARGET_TEMPERATURE in keys

    @pytest.mark.asyncio
    async def test_not_created_when_smart_grid_is_off(self):
        # Decoded, as the SmartGridMode datatype reports it on a real unit.
        keys = await self._setup_keys(self._coordinator("off"))
        assert not (self._KEYS & keys)
        # Other numbers are unaffected - the gate is not tearing the platform
        # down wholesale.
        assert SK.DHW_TARGET_TEMPERATURE in keys


# ===========================================================================
# LuxtronikNumberEntity
# ===========================================================================


class TestLuxtronikNumberEntity:
    def _make_number(self, param_key="ID_Einst_BWS_akt", value=50.0, factor=None):
        from custom_components.luxtronik2.number import LuxtronikNumberEntity

        data = make_coordinator_data(parameters={param_key: value})
        coord = _mock_coordinator(data)
        desc = LuxtronikNumberDescription(
            key=SK.DHW_TARGET_TEMPERATURE,
            luxtronik_key=LP.P0002_DHW_TARGET_TEMPERATURE,
            device_key=DeviceKey.domestic_water,
            factor=factor,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikNumberEntity(
                MagicMock(), entry, coord, desc, DeviceKey.domestic_water
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_number()
        assert entity.entity_id == f"number.{DOMAIN}_{SK.DHW_TARGET_TEMPERATURE}"

    def test_handle_coordinator_update_float(self):
        entity, _ = self._make_number(value=50.0)
        data = make_coordinator_data(parameters={"ID_Einst_BWS_akt": 50.0})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 50.0

    def test_handle_coordinator_update_with_factor(self):
        entity, _ = self._make_number(value=500, factor=0.1)
        data = make_coordinator_data(parameters={"ID_Einst_BWS_akt": 500})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 50.0

    def test_handle_coordinator_update_none(self):
        entity, _ = self._make_number()
        data = make_coordinator_data(parameters={})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_number()
        coord.data = None
        entity._handle_coordinator_update(None)

    def test_handle_coordinator_update_non_numeric(self):
        entity, _ = self._make_number()
        data = make_coordinator_data(parameters={"ID_Einst_BWS_akt": "some_string"})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == "some_string"

    @pytest.mark.asyncio
    async def test_set_native_value(self):
        entity, _ = self._make_number()
        entity._debouncer = MagicMock()
        entity._debouncer.async_call = AsyncMock()
        await entity.async_set_native_value(55.0)
        assert entity._pending_value == 55.0
        entity._debouncer.async_call.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_set_native_value_with_factor(self):
        entity, coord = self._make_number(factor=0.1)
        entity._pending_value = 50.0
        await entity._async_set_native_value()
        coord.async_write.assert_called_once()
        # value / factor = 50.0 / 0.1 = 500
        call_args = coord.async_write.call_args
        assert call_args[0][1] == 500

    @pytest.mark.asyncio
    async def test_async_set_native_value_negative_passes_through(self):
        """The Smart Grid heating reduction is the only negative value this
        integration writes. It carries no `factor`, so the float must reach
        `async_write` unconverted and the library's Kelvin datatype does the
        x10 - a factor applied here would double-scale it. #765
        """
        from custom_components.luxtronik2.number import LuxtronikNumberEntity

        data = make_coordinator_data(parameters={"SMART_GRID_HEATING_REDUCTION": -2.0})
        coord = _mock_coordinator(data)
        desc = LuxtronikNumberDescription(
            key=SK.SMART_GRID_HEATING_REDUCTION,
            luxtronik_key=LP.P1120_SMART_GRID_HEATING_REDUCTION,
            device_key=DeviceKey.heating,
        )
        entry = _mock_entry()
        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikNumberEntity(
                MagicMock(), entry, coord, desc, DeviceKey.heating
            )
        _patch_entity_hass(entity)

        entity._pending_value = -1.5
        await entity._async_set_native_value()

        coord.async_write.assert_called_once()
        assert coord.async_write.call_args[0][1] == -1.5

    @pytest.mark.asyncio
    async def test_async_set_native_value_no_pending(self):
        entity, coord = self._make_number()
        entity._pending_value = None
        await entity._async_set_native_value()
        coord.async_write.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_native_value_reverts_on_write_failure(self):
        """I3b: a debounced write has no caller left to raise to, so on
        failure the entity must re-sync itself to the device's actual
        value immediately instead of leaving the rejected value showing."""
        entity, coord = self._make_number(value=50.0)
        coord.async_write = AsyncMock(side_effect=HomeAssistantError("rejected"))
        entity._pending_value = 55.0
        await entity._async_set_native_value()
        coord.async_write.assert_called_once()
        assert entity._attr_native_value == 50.0
        entity.async_write_ha_state.assert_called()


# ===========================================================================
# async_setup_entry — date
# ===========================================================================


class TestDateAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_skips_when_no_update_success(self):
        from custom_components.luxtronik2.date import async_setup_entry

        coord = _mock_coordinator(last_update_success=False)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        await async_setup_entry(MagicMock(), entry, add)
        assert [e for c in add.call_args_list for e in c.args[0]] == []


# ===========================================================================
# LuxtronikDateEntity
# ===========================================================================


class TestLuxtronikDateEntity:
    def _make_date_entity(self, param_key="ID_SU_FstdBw", value=1):
        from custom_components.luxtronik2.date import LuxtronikDateEntity

        data = make_coordinator_data(parameters={param_key: value})
        coord = _mock_coordinator(data)
        desc = LuxtronikDateEntityDescription(
            key=SK.AWAY_DHW_STARTDATE,
            luxtronik_key=LP.P0732_AWAY_DHW_STARTDATE,
            device_key=DeviceKey.domestic_water,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikDateEntity(
                MagicMock(), entry, coord, desc, DeviceKey.domestic_water
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_date_entity()
        assert entity.entity_id == f"date.{DOMAIN}_{SK.AWAY_DHW_STARTDATE}"

    def test_handle_coordinator_update_timestamp(self):
        # Use a known timestamp
        ts = datetime(2025, 1, 15, 12, 0, 0).timestamp()
        entity, _ = self._make_date_entity(value=ts)
        data = make_coordinator_data(parameters={"ID_SU_FstdBw": ts})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == date(2025, 1, 15)

    def test_handle_coordinator_update_timestamp_is_utc_anchored(self):
        """M8: date() must come from a UTC-interpreted timestamp, independent
        of the host's local timezone (previously used naive fromtimestamp())."""
        ts = datetime(2025, 1, 15, 0, 0, 0, tzinfo=UTC).timestamp()
        entity, _ = self._make_date_entity(value=ts)
        data = make_coordinator_data(parameters={"ID_SU_FstdBw": ts})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == date(2025, 1, 15)

    def test_handle_coordinator_update_date_object(self):
        d = date(2025, 6, 15)
        entity, _ = self._make_date_entity()
        data = make_coordinator_data(parameters={"ID_SU_FstdBw": d})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == d

    def test_handle_coordinator_update_none(self):
        entity, _ = self._make_date_entity()
        data = make_coordinator_data(parameters={})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None

    def test_handle_coordinator_update_string_value(self):
        entity, _ = self._make_date_entity()
        data = make_coordinator_data(parameters={"ID_SU_FstdBw": "not-a-date"})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None

    def test_handle_coordinator_update_invalid_timestamp(self):
        entity, _ = self._make_date_entity()
        data = make_coordinator_data(parameters={"ID_SU_FstdBw": -999999999999})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_date_entity()
        coord.data = None
        entity._handle_coordinator_update(None)

    @pytest.mark.asyncio
    async def test_set_value(self):
        entity, coord = self._make_date_entity()
        d = date(2025, 7, 1)
        await entity.async_set_value(d)
        assert entity._attr_native_value == d
        coord.async_write.assert_called_once()


# ===========================================================================
# async_setup_entry — sensor
# ===========================================================================


class TestSensorAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_skips_when_no_update_success(self):
        from custom_components.luxtronik2.sensor import async_setup_entry

        coord = _mock_coordinator(last_update_success=False)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        await async_setup_entry(MagicMock(), entry, add)
        assert [e for c in add.call_args_list for e in c.args[0]] == []

    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.sensor import async_setup_entry

        data = make_coordinator_data(
            calculations={
                "ID_WEB_Temperatur_TRL": 35.0,
                "ID_WEB_Temperatur_TA": 10.0,
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            }
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        assert add.called


# ===========================================================================
# LuxtronikSensorEntity
# ===========================================================================


class TestLuxtronikSensorEntity:
    def _make_sensor(self, calc_key="ID_WEB_Temperatur_TRL", value=35.0, **desc_kw):
        from custom_components.luxtronik2.sensor import LuxtronikSensorEntity

        data = make_coordinator_data(calculations={calc_key: value})
        coord = _mock_coordinator(data)
        desc = LuxtronikSensorDescription(
            key=SK.FLOW_OUT_TEMPERATURE,
            luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
            device_key=DeviceKey.heating,
            **desc_kw,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikSensorEntity(
                MagicMock(), entry, coord, desc, DeviceKey.heating
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_sensor()
        assert entity.entity_id == f"sensor.{DOMAIN}_{SK.FLOW_OUT_TEMPERATURE}"
        assert entity._attr_unique_id == entity.entity_id

    def test_handle_coordinator_update_float(self):
        entity, _ = self._make_sensor(value=35.5)
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 35.5})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 35.5

    def test_handle_coordinator_update_with_factor(self):
        entity, _ = self._make_sensor(value=350, factor=0.1)
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 350})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == pytest.approx(35.0)

    def test_handle_coordinator_update_with_precision(self):
        entity, _ = self._make_sensor(value=35.567, native_precision=1)
        data = make_coordinator_data(calculations={"ID_WEB_Temperatur_TRL": 35.567})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == 35.6

    def test_handle_coordinator_update_none_value(self):
        entity, _ = self._make_sensor()
        data = make_coordinator_data(calculations={})
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value is None

    def test_handle_coordinator_update_string_value(self):
        entity, _ = self._make_sensor(value="some_status")
        data = make_coordinator_data(
            calculations={"ID_WEB_Temperatur_TRL": "some_status"}
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_native_value == "some_status"

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_sensor()
        coord.data = None
        entity._handle_coordinator_update(None)


# ===========================================================================
# LuxtronikStatusSensorEntity — SmartGrid
# ===========================================================================


class TestSmartGridSensor:
    def _make_smart_grid(self, evu=0, evu2=0, sg_enabled=1, rfv=0.0, rfv_type=0):
        from custom_components.luxtronik2.sensor import LuxtronikStatusSensorEntity

        data = make_coordinator_data(
            calculations={
                "ID_WEB_EVUin": evu,
                "ID_WEB_HZIO_EVU2": evu2,
                "ID_WEB_Temperatur_RFV": rfv,
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
            parameters={
                "ID_Einst_SmartGrid": sg_enabled,
                "ID_Einst_RFVEinb_akt": rfv_type,
            },
        )
        coord = _mock_coordinator(data)
        desc = LuxtronikSensorDescription(
            key=SK.SMART_GRID_STATUS,
            luxtronik_key=LC.UNSET,
            device_key=DeviceKey.heatpump,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikStatusSensorEntity(
                MagicMock(), entry, coord, desc, DeviceKey.heatpump
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_smart_grid_locked(self):
        entity, _ = self._make_smart_grid(evu=1, evu2=0)
        entity._handle_coordinator_update()
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        assert entity._attr_native_value == LuxSmartGridStatus.locked

    def test_smart_grid_reduced(self):
        entity, _ = self._make_smart_grid(evu=0, evu2=0)
        entity._handle_coordinator_update()
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        assert entity._attr_native_value == LuxSmartGridStatus.reduced

    def test_smart_grid_normal(self):
        entity, _ = self._make_smart_grid(evu=0, evu2=1)
        entity._handle_coordinator_update()
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        assert entity._attr_native_value == LuxSmartGridStatus.normal

    def test_smart_grid_increased(self):
        entity, _ = self._make_smart_grid(evu=1, evu2=1)
        entity._handle_coordinator_update()
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        assert entity._attr_native_value == LuxSmartGridStatus.increased

    def test_smart_grid_disabled(self):
        entity, _ = self._make_smart_grid(sg_enabled=0)
        entity._handle_coordinator_update()
        assert entity.available is False
        assert entity._attr_native_value is None

    def test_smart_grid_rfv_wiring_normal(self):
        """Luxtronik 2.0 with SG2 on the RFV terminal, display state 3 (#669)."""
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        entity, _ = self._make_smart_grid(evu=0, evu2=0, rfv=-5.0)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.normal

    def test_smart_grid_rfv_wiring_reduced(self):
        """Same unit with SG2 open, display state 2 (#669)."""
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        entity, _ = self._make_smart_grid(evu=0, evu2=0, rfv=5.0)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.reduced

    def test_smart_grid_rfv_wiring_locked(self):
        """Same unit with SG1 closed, display state 1 (#669).

        The dump behind this row is the one the earlier fix never had.
        """
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        entity, _ = self._make_smart_grid(evu=1, evu2=0, rfv=5.0)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.locked

    def test_smart_grid_room_station_still_uses_hzio(self):
        """A configured room station never doubles as SG2."""
        from custom_components.luxtronik2.const import LuxSmartGridStatus

        entity, _ = self._make_smart_grid(evu=1, evu2=0, rfv=-5.0, rfv_type=4)
        entity._handle_coordinator_update()
        assert entity._attr_native_value == LuxSmartGridStatus.locked


# ===========================================================================
# async_setup_entry — select
# ===========================================================================


class TestSelectAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_skips_when_no_update_success(self):
        from custom_components.luxtronik2.select import async_setup_entry

        coord = _mock_coordinator(last_update_success=False)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        await async_setup_entry(MagicMock(), entry, add)
        assert [e for c in add.call_args_list for e in c.args[0]] == []

    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.select import async_setup_entry

        data = make_coordinator_data(
            parameters={
                "ID_Einst_BwTDI_akt_MO": 1,
                "ID_Einst_BwTDI_akt_DI": 0,
                "ID_Einst_BwTDI_akt_MI": 0,
                "ID_Einst_BwTDI_akt_DO": 0,
                "ID_Einst_BwTDI_akt_FR": 0,
                "ID_Einst_BwTDI_akt_SA": 0,
                "ID_Einst_BwTDI_akt_SO": 0,
                "ID_Einst_BwTDI_akt_AL": 0,
                "ID_Ba_Hz_akt": "Automatic",
                "ID_Ba_Bw_akt": "Automatic",
            }
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        assert add.called
        entities = add.call_args[0][0]
        assert len(entities) > 0


# ===========================================================================
# LuxtronikThermalDesinfectionDaySelector
# ===========================================================================


class TestThermalDesinfectionDaySelector:
    def _make_tdi_selector(self, day_values=None):
        from custom_components.luxtronik2.select import (
            LuxtronikThermalDesinfectionDaySelector,
        )

        day_params = {
            "ID_Einst_BwTDI_akt_MO": 0,
            "ID_Einst_BwTDI_akt_DI": 0,
            "ID_Einst_BwTDI_akt_MI": 0,
            "ID_Einst_BwTDI_akt_DO": 0,
            "ID_Einst_BwTDI_akt_FR": 0,
            "ID_Einst_BwTDI_akt_SA": 0,
            "ID_Einst_BwTDI_akt_SO": 0,
            "ID_Einst_BwTDI_akt_AL": 0,
        }
        if day_values:
            day_params.update(day_values)

        data = make_coordinator_data(parameters=day_params)
        coord = _mock_coordinator(data)
        from custom_components.luxtronik2.const import LuxDaySelectorParameter

        desc = LuxtronikSelectEntityDescription(
            key=SK.THERMAL_DESINFECTION_DAY,
            device_key=DeviceKey.domestic_water,
            luxtronik_key=LuxDaySelectorParameter.MONDAY,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikThermalDesinfectionDaySelector(
                entry, coord, desc, DeviceKey.domestic_water
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_tdi_selector()
        assert "thermal_desinfection_day" in entity.entity_id

    def test_handle_coordinator_update_monday(self):
        entity, _ = self._make_tdi_selector({"ID_Einst_BwTDI_akt_MO": 1})
        data = make_coordinator_data(
            parameters={
                "ID_Einst_BwTDI_akt_MO": 1,
                "ID_Einst_BwTDI_akt_DI": 0,
                "ID_Einst_BwTDI_akt_MI": 0,
                "ID_Einst_BwTDI_akt_DO": 0,
                "ID_Einst_BwTDI_akt_FR": 0,
                "ID_Einst_BwTDI_akt_SA": 0,
                "ID_Einst_BwTDI_akt_SO": 0,
                "ID_Einst_BwTDI_akt_AL": 0,
            }
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_current_option == "monday"

    def test_handle_coordinator_update_none_selected(self):
        entity, _ = self._make_tdi_selector()
        data = make_coordinator_data(
            parameters={
                "ID_Einst_BwTDI_akt_MO": 0,
                "ID_Einst_BwTDI_akt_DI": 0,
                "ID_Einst_BwTDI_akt_MI": 0,
                "ID_Einst_BwTDI_akt_DO": 0,
                "ID_Einst_BwTDI_akt_FR": 0,
                "ID_Einst_BwTDI_akt_SA": 0,
                "ID_Einst_BwTDI_akt_SO": 0,
                "ID_Einst_BwTDI_akt_AL": 0,
            }
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_current_option == "none"

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_tdi_selector()
        coord.data = None
        entity._handle_coordinator_update(None)

    @pytest.mark.asyncio
    async def test_select_option(self):
        entity, coord = self._make_tdi_selector()
        # async_write returns updated data with Wednesday=1
        updated_data = make_coordinator_data(
            parameters={
                "ID_Einst_BwTDI_akt_MO": 0,
                "ID_Einst_BwTDI_akt_DI": 0,
                "ID_Einst_BwTDI_akt_MI": 1,
                "ID_Einst_BwTDI_akt_DO": 0,
                "ID_Einst_BwTDI_akt_FR": 0,
                "ID_Einst_BwTDI_akt_SA": 0,
                "ID_Einst_BwTDI_akt_SO": 0,
                "ID_Einst_BwTDI_akt_AL": 0,
            }
        )
        coord.async_write = AsyncMock(return_value=updated_data)
        await entity.async_select_option("wednesday")
        assert entity._attr_current_option == "wednesday"


# ===========================================================================
# LuxtronikModeSelector
# ===========================================================================


class TestLuxtronikModeSelector:
    def _make_mode_selector(self, param_key="ID_Ba_Hz_akt", value="Automatic"):
        from custom_components.luxtronik2.select import LuxtronikModeSelector

        data = make_coordinator_data(parameters={param_key: value})
        coord = _mock_coordinator(data)
        desc = LuxtronikSelectEntityDescription(
            key=SK.HEATING_MODE_SELECTOR,
            device_key=DeviceKey.heating,
            luxtronik_key=LP.P0003_MODE_HEATING,
        )
        entry = _mock_entry()
        options = [str(x.value) for x in LuxMode]

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikModeSelector(
                entry=entry,
                coordinator=coord,
                description=desc,
                device_info_ident=DeviceKey.heating,
                lux_parameter=LP.P0003_MODE_HEATING,
                options=options,
            )
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_mode_selector()
        assert SK.HEATING_MODE_SELECTOR in entity.entity_id

    def test_options_are_normalized(self):
        entity, _ = self._make_mode_selector()
        assert entity._attr_options == [
            "off",
            "automatic",
            "second_heatsource",
            "party",
            "holidays",
        ]

    def test_handle_coordinator_update_valid(self):
        entity, _ = self._make_mode_selector(value="Automatic")
        data = make_coordinator_data(parameters={"ID_Ba_Hz_akt": "Automatic"})
        entity._handle_coordinator_update(data)
        assert entity._attr_current_option == "automatic"

    def test_handle_coordinator_update_invalid_option(self):
        entity, _ = self._make_mode_selector(value="InvalidMode")
        data = make_coordinator_data(parameters={"ID_Ba_Hz_akt": "InvalidMode"})
        entity._handle_coordinator_update(data)
        # Should not change current_option when value is not in options
        assert entity._attr_current_option is None

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_mode_selector()
        coord.data = None
        entity._handle_coordinator_update(None)

    @pytest.mark.asyncio
    async def test_select_valid_option(self):
        entity, coord = self._make_mode_selector()
        await entity.async_select_option("off")
        coord.async_write.assert_called_once_with("ID_Ba_Hz_akt", "Off")

    @pytest.mark.asyncio
    async def test_select_invalid_option(self):
        entity, coord = self._make_mode_selector()
        await entity.async_select_option("NotAMode")
        coord.async_write.assert_not_called()


# ===========================================================================
# async_setup_entry — water_heater
# ===========================================================================


class TestWaterHeaterAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_skips_when_no_update_success(self):
        from custom_components.luxtronik2.water_heater import async_setup_entry

        coord = _mock_coordinator(last_update_success=False)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        await async_setup_entry(MagicMock(), entry, add)
        assert [e for c in add.call_args_list for e in c.args[0]] == []

    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.water_heater import async_setup_entry

        data = make_coordinator_data(
            parameters={
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_BWS_akt": 50.0,
            },
            calculations={
                "ID_WEB_Temperatur_TBW": 45.0,
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        add.assert_called_once()
        entities = add.call_args[0][0]
        assert len(entities) > 0


# ===========================================================================
# LuxtronikWaterHeater
# ===========================================================================


class TestLuxtronikWaterHeater:
    def _make_water_heater(
        self,
        mode="Automatic",
        current_temp=45.0,
        target_temp=50.0,
        status="heating",
    ):
        from homeassistant.components.water_heater import WaterHeaterEntityFeature
        from homeassistant.const import UnitOfTemperature

        from custom_components.luxtronik2.water_heater import LuxtronikWaterHeater

        data = make_coordinator_data(
            parameters={
                "ID_Ba_Bw_akt": mode,
                "ID_Einst_BWS_akt": target_temp,
            },
            calculations={
                "ID_WEB_Temperatur_TBW": current_temp,
                "ID_WEB_WP_BZ_akt": status,
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        coord = _mock_coordinator(data)
        desc = LuxtronikWaterHeaterDescription(
            key=SK.DOMESTIC_WATER,
            luxtronik_key=LP.P0004_MODE_DHW,
            luxtronik_key_current_temperature=LC.C0017_DHW_TEMPERATURE,
            luxtronik_key_target_temperature=LP.P0002_DHW_TARGET_TEMPERATURE,
            luxtronik_key_current_action=LC.C0080_STATUS,
            luxtronik_action_heating=LuxOperationMode.domestic_water,
            temperature_unit=UnitOfTemperature.CELSIUS,
            operation_list=["off", "heat_pump", "electric", "performance"],
            supported_features=(
                WaterHeaterEntityFeature.OPERATION_MODE
                | WaterHeaterEntityFeature.TARGET_TEMPERATURE
                | WaterHeaterEntityFeature.AWAY_MODE
            ),
            device_key=DeviceKey.domestic_water,
        )
        entry = _mock_entry()

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikWaterHeater(MagicMock(), entry, coord, desc)
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_water_heater()
        assert SK.DOMESTIC_WATER in entity.entity_id

    def test_handle_coordinator_update(self):
        entity, _ = self._make_water_heater(mode="Automatic")
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Bw_akt": "Automatic",
                "ID_Einst_BWS_akt": 50.0,
            },
            calculations={
                "ID_WEB_Temperatur_TBW": 45.0,
                "ID_WEB_WP_BZ_akt": "hot_water",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_current_operation == "heat_pump"

    def test_handle_coordinator_update_off_mode(self):
        entity, _ = self._make_water_heater(mode="Off")
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Bw_akt": "Off",
                "ID_Einst_BWS_akt": 50.0,
            },
            calculations={
                "ID_WEB_Temperatur_TBW": 45.0,
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_current_operation == "off"

    def test_handle_coordinator_update_holidays(self):
        entity, _ = self._make_water_heater(mode="Holidays")
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Bw_akt": "Holidays",
                "ID_Einst_BWS_akt": 50.0,
            },
            calculations={
                "ID_WEB_Temperatur_TBW": 45.0,
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
            },
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_is_away_mode_on is True

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_water_heater()
        coord.data = None
        entity._handle_coordinator_update(None)

    def test_hvac_action_heating(self):
        entity, _ = self._make_water_heater()
        entity._current_action = LuxOperationMode.domestic_water
        from homeassistant.components.climate.const import HVACAction

        assert entity.hvac_action == HVACAction.HEATING

    def test_hvac_action_off(self):
        entity, _ = self._make_water_heater()
        entity._current_action = "something_else"
        from homeassistant.components.climate.const import HVACAction

        assert entity.hvac_action == HVACAction.OFF

    @pytest.mark.asyncio
    async def test_set_operation_mode(self):
        entity, coord = self._make_water_heater()
        await entity.async_set_operation_mode("off")
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_temperature(self):
        entity, _ = self._make_water_heater()
        entity._debouncer_set_temp = MagicMock()
        entity._debouncer_set_temp.async_call = AsyncMock()
        await entity.async_set_temperature(temperature=55.0)
        assert entity._pending_temperature == 55.0
        entity._debouncer_set_temp.async_call.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_write_temperature(self):
        entity, coord = self._make_water_heater()
        entity._pending_temperature = 55.0
        await entity._async_write_temperature()
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_write_temperature_no_pending(self):
        entity, coord = self._make_water_heater()
        entity._pending_temperature = None
        await entity._async_write_temperature()
        coord.async_write.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_write_temperature_reverts_on_write_failure(self):
        """I3b: a debounced write has no caller left to raise to, so on
        failure the entity must re-sync itself to the device's actual
        value immediately instead of leaving the rejected value showing."""
        entity, coord = self._make_water_heater(target_temp=50.0)
        coord.async_write = AsyncMock(side_effect=HomeAssistantError("rejected"))
        entity._pending_temperature = 55.0
        await entity._async_write_temperature()
        coord.async_write.assert_called_once()
        assert entity.native_target_temperature == 50.0
        entity.async_write_ha_state.assert_called()

    @pytest.mark.asyncio
    async def test_turn_away_mode_on(self):
        entity, coord = self._make_water_heater()
        entity._attr_current_operation = "heat_pump"
        await entity.async_turn_away_mode_on()
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_turn_away_mode_off(self):
        entity, coord = self._make_water_heater()
        entity._last_operation_mode_before_away = "heat_pump"
        await entity.async_turn_away_mode_off()
        coord.async_write.assert_called()

    @pytest.mark.asyncio
    async def test_turn_away_mode_off_no_previous(self):
        entity, coord = self._make_water_heater()
        entity._last_operation_mode_before_away = None
        await entity.async_turn_away_mode_off()
        coord.async_write.assert_called()

    def test_max_temp_with_key(self):
        entity, _ = self._make_water_heater()
        # max_temp property reads from coordinator
        temp = entity.max_temp
        assert isinstance(temp, float)

    def test_max_temp_fallback(self):
        entity, _ = self._make_water_heater()

        with patch(
            "custom_components.luxtronik2.water_heater.key_exists",
            return_value=False,
        ):
            assert entity.max_temp == 65.0


# ===========================================================================
# async_setup_entry — climate
# ===========================================================================


class TestClimateAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_adds_entities(self):
        from custom_components.luxtronik2.climate import async_setup_entry

        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "HEATING_TARGET_TEMP_ROOM_THERMOSTAT": 21.0,
                "ID_Einst_BA_Kuehl_akt": "Off",
                "ID_Einst_KuehlFreig_akt": 20.0,
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_RBE_RT_Ist": 22.0,
                "ID_WEB_RBE_RT_Soll": 21.0,
            },
        )
        coord = _mock_coordinator(data)
        entry = _mock_entry()
        entry.runtime_data = coord
        entry.options = {}
        add = MagicMock()

        with patch("homeassistant.helpers.frame.report_usage"):
            await async_setup_entry(MagicMock(), entry, add)

        add.assert_called_once()
        entities = add.call_args[0][0]
        assert len(entities) > 0


# ===========================================================================
# LuxtronikThermostat
# ===========================================================================


class TestLuxtronikThermostat:
    def _make_thermostat(self, mode="Automatic", status="heating", target=21.0):
        from custom_components.luxtronik2.climate import LuxtronikThermostat
        from custom_components.luxtronik2.const import (
            LuxCalculation,
            LuxParameter,
        )

        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": mode,
                "HEATING_TARGET_TEMP_ROOM_THERMOSTAT": target,
            },
            calculations={
                "ID_WEB_WP_BZ_akt": status,
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_RBE_RT_Ist": 22.0,
                "ID_WEB_RBE_RT_Soll": target,
            },
        )
        coord = _mock_coordinator(data)
        desc = LuxtronikClimateDescription(
            key=SK.HEATING,
            hvac_modes=[HVACMode.HEAT, HVACMode.OFF],
            hvac_mode_mapping={
                LuxMode.off: HVACMode.OFF.value,
                LuxMode.automatic: HVACMode.HEAT.value,
                LuxMode.second_heatsource: HVACMode.HEAT.value,
                LuxMode.party: HVACMode.HEAT.value,
                LuxMode.holidays: HVACMode.HEAT.value,
            },
            hvac_action_mapping={
                LuxOperationMode.heating: HVACAction.HEATING.value,
                LuxOperationMode.domestic_water: HVACAction.IDLE.value,
                LuxOperationMode.swimming_pool_solar: "unknown",
                LuxOperationMode.evu: HVACAction.IDLE.value,
                LuxOperationMode.defrost: HVACAction.IDLE.value,
                LuxOperationMode.no_request: HVACAction.IDLE.value,
                LuxOperationMode.heating_external_source: HVACAction.HEATING.value,
                LuxOperationMode.cooling: HVACAction.IDLE.value,
            },
            preset_modes=[PRESET_NONE, PRESET_AWAY, PRESET_BOOST],
            supported_features=(
                ClimateEntityFeature.PRESET_MODE
                | ClimateEntityFeature.TURN_OFF
                | ClimateEntityFeature.TURN_ON
                | ClimateEntityFeature.TARGET_TEMPERATURE
            ),
            luxtronik_key=LuxParameter.P0003_MODE_HEATING,
            luxtronik_key_target_temperature=LuxParameter.P1148_HEATING_TARGET_TEMP_ROOM_THERMOSTAT,
            luxtronik_key_current_action=LuxCalculation.C0080_STATUS,
            luxtronik_action_active=LuxOperationMode.heating,
            temperature_unit=UnitOfTemperature.CELSIUS,
            translation_key_name="heating_controller",
            device_key=DeviceKey.heating,
        )
        entry = _mock_entry()
        entry.options = {}

        with patch("homeassistant.helpers.frame.report_usage"):
            entity = LuxtronikThermostat(MagicMock(), entry, coord, desc)
        _patch_entity_hass(entity)
        return entity, coord

    def test_entity_id(self):
        entity, _ = self._make_thermostat()
        assert SK.HEATING in entity.entity_id

    def test_handle_coordinator_update_heating(self):
        entity, _ = self._make_thermostat(mode="Automatic", status="heating")
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Automatic",
                "HEATING_TARGET_TEMP_ROOM_THERMOSTAT": 21.0,
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "heating",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_RBE_RT_Ist": 22.0,
                "ID_WEB_RBE_RT_Soll": 21.0,
            },
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_hvac_mode == HVACMode.HEAT.value
        assert entity._attr_hvac_action == HVACAction.HEATING.value

    def test_handle_coordinator_update_off(self):
        entity, _ = self._make_thermostat(mode="Off", status="no_request")
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Off",
                "HEATING_TARGET_TEMP_ROOM_THERMOSTAT": 21.0,
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "no_request",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_RBE_RT_Ist": 22.0,
                "ID_WEB_RBE_RT_Soll": 21.0,
            },
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_hvac_mode == HVACMode.OFF.value

    def test_handle_coordinator_update_none_data(self):
        entity, coord = self._make_thermostat()
        coord.data = None
        entity._handle_coordinator_update(None)

    def test_handle_coordinator_update_preset_away(self):
        entity, _ = self._make_thermostat(mode="Holidays")
        data = make_coordinator_data(
            parameters={
                "ID_Ba_Hz_akt": "Holidays",
                "HEATING_TARGET_TEMP_ROOM_THERMOSTAT": 21.0,
            },
            calculations={
                "ID_WEB_WP_BZ_akt": "no_request",
                "ID_WEB_VD1out": 1,
                "ID_WEB_ZW1out": 0,
                "ID_WEB_RBE_RT_Ist": 22.0,
                "ID_WEB_RBE_RT_Soll": 21.0,
            },
        )
        entity._handle_coordinator_update(data)
        assert entity._attr_preset_mode == PRESET_AWAY

    @pytest.mark.asyncio
    async def test_set_temperature(self):
        entity, _ = self._make_thermostat()
        entity._debouncer_set_temp = MagicMock()
        entity._debouncer_set_temp.async_call = AsyncMock()
        await entity.async_set_temperature(temperature=22.0)
        assert entity._pending_temperature == 22.0
        entity._debouncer_set_temp.async_call.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_write_temperature(self):
        entity, coord = self._make_thermostat()
        entity._pending_temperature = 22.0
        await entity._async_write_temperature()
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_write_temperature_no_pending(self):
        entity, coord = self._make_thermostat()
        entity._pending_temperature = None
        await entity._async_write_temperature()
        coord.async_write.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_write_temperature_reverts_on_write_failure(self):
        """I3b: a debounced write has no caller left to raise to, so on
        failure the entity must re-sync itself to the device's actual
        value immediately instead of leaving the rejected value showing."""
        entity, coord = self._make_thermostat(target=21.0)
        coord.async_write = AsyncMock(side_effect=HomeAssistantError("rejected"))
        entity._pending_temperature = 25.0
        await entity._async_write_temperature()
        coord.async_write.assert_called_once()
        assert entity.native_target_temperature == 21.0
        entity.async_write_ha_state.assert_called()

    @pytest.mark.asyncio
    async def test_set_hvac_mode_off(self):
        entity, coord = self._make_thermostat()
        await entity.async_set_hvac_mode(HVACMode.OFF)
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_hvac_mode_heat(self):
        entity, coord = self._make_thermostat()
        await entity.async_set_hvac_mode(HVACMode.HEAT)
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_turn_off(self):
        entity, coord = self._make_thermostat()
        await entity.async_turn_off()
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_turn_on(self):
        entity, coord = self._make_thermostat()
        await entity.async_turn_on()
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_preset_away(self):
        entity, coord = self._make_thermostat()
        await entity.async_set_preset_mode(PRESET_AWAY)
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_preset_none_restores_mode(self):
        entity, coord = self._make_thermostat()
        entity._last_hvac_mode_before_preset = LuxMode.automatic
        await entity.async_set_preset_mode(PRESET_NONE)
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_preset_none_defaults_to_off(self):
        entity, coord = self._make_thermostat()
        entity._last_hvac_mode_before_preset = None
        await entity.async_set_preset_mode(PRESET_NONE)
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_preset_boost(self):
        entity, coord = self._make_thermostat()
        await entity.async_set_preset_mode(PRESET_BOOST)
        coord.async_write.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_preset_comfort(self):
        entity, coord = self._make_thermostat()
        await entity.async_set_preset_mode(PRESET_COMFORT)
        coord.async_write.assert_called_once()

    def test_extra_restore_state_data(self):
        entity, _ = self._make_thermostat()
        data = entity.extra_restore_state_data
        assert hasattr(data, "as_dict")
        d = data.as_dict()
        assert "_attr_target_temperature" in d
