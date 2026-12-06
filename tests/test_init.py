"""Tests for custom_components.luxtronik2.__init__ (migration, setup, unload, services)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import sys
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TIMEOUT, Platform as P
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    ServiceValidationError,
)
import pytest

from conftest import make_coordinator_data
from custom_components.luxtronik2 import (
    _async_delete_legacy_devices,
    _async_update_config_entry,
    _fix_select_entity_unique_ids,
    _identifiers_exists,
    _rename_aux_heater_energy_entities,
    _up_many,
    async_migrate_entry,
    async_setup_entry,
    async_unload_entry,
    setup_hass_services,
    update_listener,
)
from custom_components.luxtronik2.const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DEVICE_ID,
    ATTR_PARAMETER,
    ATTR_VALUE,
    CHILD_DEVICE_KEYS,
    CONF_GROUP_AWAY_DATES_DHW,
    CONF_GROUP_TIMER_SCHEDULE_DHW,
    CONF_GROUP_TIMER_SCHEDULE_HEATING,
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    CONFIG_ENTRY_VERSION,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    GROUP_OPTION_KEYS,
    MIN_HA_VERSION,
    PLATFORMS,
    SERVICE_WRITE,
    WRITABLE_PARAMETER_PREFIXES,
    DeviceKey,
    SensorKey as SK,
)
from custom_components.luxtronik2.coordinator import LuxtronikCoordinator

_ENTRY_DATA = {
    CONF_HOST: "192.168.1.100",
    CONF_PORT: DEFAULT_PORT,
    CONF_TIMEOUT: DEFAULT_TIMEOUT,
    CONF_MAX_DATA_LENGTH: DEFAULT_MAX_DATA_LENGTH,
    CONF_HA_SENSOR_PREFIX: DOMAIN,
}


def _mock_entry(version=CONFIG_ENTRY_VERSION):
    entry = MagicMock()
    entry.data = _ENTRY_DATA.copy()
    entry.entry_id = "test_entry_id"
    entry.version = version
    entry.options = {}
    entry.async_on_unload = MagicMock()
    entry.add_update_listener = MagicMock(return_value=MagicMock())
    return entry


def _mock_coordinator(hass):
    coord = MagicMock()
    coord.hass = hass
    coord.data = make_coordinator_data()
    coord.manufacturer = "Alpha Innotec"
    coord.model = "LWP 10"
    coord.async_config_entry_first_refresh = AsyncMock()
    coord.async_shutdown = AsyncMock()
    coord.async_write = AsyncMock()
    return coord


# ===========================================================================
# Service write_parameter validation
# ===========================================================================


class TestWriteParameterValidation:
    """Test the write_parameter service handler validation logic."""

    def test_writable_prefix_accepted(self):
        """Verify whitelisted prefixes are accepted."""
        test_params = [
            "ID_Einst_BWS_akt",
            "ID_Ba_Hz_akt",
            "ID_Soll_BWS_akt",
            "ID_Sollwert_KuCft1_akt",
            "ID_SU_FrkdHz",
            "ID_RBE_Einflussfaktor_RT_akt",
            "Unknown_Parameter_1118",
            "HEATING_TARGET_TEMP_ROOM_THERMOSTAT",
            "ELECTRICAL_POWER_LIMIT_VALUE",
            "POWER_LIMIT_SWITCH",
            "THERMAL_POWER_LIMIT_HEATING",
        ]
        for param in test_params:
            assert param.startswith(WRITABLE_PARAMETER_PREFIXES), (
                f"{param} should be writable"
            )

    def test_non_writable_prefix_rejected(self):
        """Verify non-whitelisted prefixes are rejected."""
        forbidden_params = [
            "ID_WEB_Temperatur_TVL",
            "ID_Visi_Solar",
            "system_command",
            "admin_access",
        ]
        for param in forbidden_params:
            assert not param.startswith(WRITABLE_PARAMETER_PREFIXES), (
                f"{param} should NOT be writable"
            )


# ===========================================================================
# _identifiers_exists
# ===========================================================================


class TestIdentifiersExists:
    def test_match(self):
        idents_list = [{(DOMAIN, "abc")}, {(DOMAIN, "def")}]
        assert _identifiers_exists(idents_list, {(DOMAIN, "abc")}) is True

    def test_no_match(self):
        idents_list = [{(DOMAIN, "abc")}]
        assert _identifiers_exists(idents_list, {(DOMAIN, "xyz")}) is False

    def test_empty_list(self):
        assert _identifiers_exists([], {(DOMAIN, "abc")}) is False


# ===========================================================================
# _async_delete_legacy_devices
# ===========================================================================


class TestAsyncDeleteLegacyDevices:
    @pytest.mark.asyncio
    async def test_removes_devices_with_no_matching_identifiers(self):
        """I10 follow-up: takes an already-connected coordinator, no device I/O."""
        hass = MagicMock()
        entry = _mock_entry()

        current_device = MagicMock()
        current_device.id = "device_current"
        current_device.identifiers = {(DOMAIN, "current")}
        stale_device = MagicMock()
        stale_device.id = "device_stale"
        stale_device.identifiers = {(DOMAIN, "stale")}

        device_registry = MagicMock()
        device_registry.async_remove_device = MagicMock()
        device_registry.async_get_child_device_by_identifier.return_value = None

        coordinator = MagicMock()
        coordinator.device_infos = {DeviceKey.heatpump: MagicMock()}
        coordinator.device_identifiers.return_value = {(DOMAIN, "current")}

        with (
            patch(
                "custom_components.luxtronik2.dr.async_get",
                return_value=device_registry,
            ),
            patch(
                "custom_components.luxtronik2.dr.async_entries_for_config_entry",
                return_value=[current_device, stale_device],
            ),
        ):
            await _async_delete_legacy_devices(hass, entry, coordinator)

        device_registry.async_remove_device.assert_called_once_with("device_stale")

    @pytest.mark.asyncio
    async def test_keeps_devices_matching_current_identifiers(self):
        """A device matching a current coordinator identifier is never removed."""
        hass = MagicMock()
        entry = _mock_entry()

        device = MagicMock()
        device.id = "device_current"
        device.identifiers = {(DOMAIN, "current")}

        device_registry = MagicMock()
        device_registry.async_remove_device = MagicMock()
        device_registry.async_get_child_device_by_identifier.return_value = None

        coordinator = MagicMock()
        coordinator.device_infos = {DeviceKey.heatpump: MagicMock()}
        coordinator.device_identifiers.return_value = {(DOMAIN, "current")}

        with (
            patch(
                "custom_components.luxtronik2.dr.async_get",
                return_value=device_registry,
            ),
            patch(
                "custom_components.luxtronik2.dr.async_entries_for_config_entry",
                return_value=[device],
            ),
        ):
            await _async_delete_legacy_devices(hass, entry, coordinator)

        device_registry.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_prunes_only_child_devices_missing_from_device_infos(self):
        """A configured circuit's child is kept; an unconfigured one's removed.

        The end-to-end tests cannot pin this: HA restores a removed child and
        its entities from the deleted stores on the next setup.
        """
        hass = MagicMock()
        entry = _mock_entry()

        children = {
            (DOMAIN, f"uid_{key}"): MagicMock(id=f"child_{key}")
            for key in CHILD_DEVICE_KEYS
        }
        device_registry = MagicMock()
        device_registry.async_get_child_device_by_identifier.side_effect = (
            lambda identifier, _entry_id: children.get(identifier)
        )

        coordinator = MagicMock()
        coordinator.device_infos = {
            DeviceKey.heatpump: MagicMock(),
            DeviceKey.energy_management: MagicMock(),
            DeviceKey.mixing_circuit_1: MagicMock(),
        }
        coordinator.device_identifiers.side_effect = lambda key: {
            (DOMAIN, f"uid_{key}")
        }

        with (
            patch(
                "custom_components.luxtronik2.dr.async_get",
                return_value=device_registry,
            ),
            patch(
                "custom_components.luxtronik2.dr.async_entries_for_config_entry",
                return_value=[],
            ),
        ):
            await _async_delete_legacy_devices(hass, entry, coordinator)

        removed = {
            c.args[0] for c in device_registry.async_remove_device.call_args_list
        }
        assert removed == {
            f"child_{DeviceKey.mixing_circuit_2}",
            f"child_{DeviceKey.mixing_circuit_3}",
            f"child_{DeviceKey.circulation_pump}",
            f"child_{DeviceKey.solar}",
        }


# ===========================================================================
# _async_update_config_entry
# ===========================================================================


class TestAsyncUpdateConfigEntry:
    @pytest.mark.asyncio
    async def test_updates_entry(self):
        hass = MagicMock()
        entry = _mock_entry()
        await _async_update_config_entry(hass, entry, {"key": "val"}, 5)
        hass.config_entries.async_update_entry.assert_called_once_with(
            entry, data={"key": "val"}, version=5
        )


# ===========================================================================
# _up_many
# ===========================================================================


class TestUpMany:
    @pytest.mark.asyncio
    async def test_rename_success(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _up_many(
                hass,
                entry,
                {P.SENSOR: [("old_key", SK.FLOW_OUT_TEMPERATURE)]},
            )
        ent_reg.async_update_entity.assert_called_once()

    @pytest.mark.asyncio
    async def test_rename_key_error(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_update_entity.side_effect = KeyError("not found")
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            # Should not raise
            await _up_many(
                hass,
                entry,
                {P.SENSOR: [("old_key", SK.FLOW_OUT_TEMPERATURE)]},
            )

    @pytest.mark.asyncio
    async def test_rename_value_error(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_update_entity.side_effect = ValueError("conflict")
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _up_many(
                hass,
                entry,
                {P.SENSOR: [("old_key", SK.FLOW_OUT_TEMPERATURE)]},
            )

    @pytest.mark.asyncio
    async def test_rename_generic_exception(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_update_entity.side_effect = RuntimeError("unexpected")
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _up_many(
                hass,
                entry,
                {P.SENSOR: [("old_key", SK.FLOW_OUT_TEMPERATURE)]},
            )


# ===========================================================================
# _fix_select_entity_unique_ids
# ===========================================================================


class TestFixSelectEntityUniqueIds:
    @pytest.mark.asyncio
    async def test_migrates_old_unique_id(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = "select.luxtronik2_old"
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _fix_select_entity_unique_ids(hass, entry)
        assert ent_reg.async_update_entity.call_count == 3  # 3 select keys

    @pytest.mark.asyncio
    async def test_skips_when_no_old_entity(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _fix_select_entity_unique_ids(hass, entry)
        ent_reg.async_update_entity.assert_not_called()

    @pytest.mark.asyncio
    async def test_handles_value_error(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = "select.luxtronik2_old"
        ent_reg.async_update_entity.side_effect = ValueError("conflict")
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _fix_select_entity_unique_ids(hass, entry)


# ===========================================================================
# _rename_aux_heater_energy_entities
# ===========================================================================


class TestRenameAuxHeaterEnergyEntities:
    """The v9->v10 rename of the two aux heater energy counters (#733).

    The old key strings are the load-bearing half: a typo there matches no
    existing entity, so the rename silently no-ops and the user is left with
    an orphaned entity plus a fresh empty one. They are literals here on
    purpose - deriving them from SensorKey would defeat the check, since
    that is exactly what the migration moved away from.
    """

    @pytest.mark.asyncio
    async def test_renames_both_counters_to_register_named_keys(self):
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _rename_aux_heater_energy_entities(hass, entry)

        renames = {
            call.args[0]: call.kwargs["new_entity_id"]
            for call in ent_reg.async_update_entity.call_args_list
        }
        prefix = entry.data[CONF_HA_SENSOR_PREFIX]
        assert renames == {
            f"sensor.{prefix}_additional_heat_generator_amount_counter": (
                f"sensor.{prefix}_additional_heat_generator_energy_p1059"
            ),
            f"sensor.{prefix}_second_heat_generator_amount_counter": (
                f"sensor.{prefix}_additional_heat_generator_energy_p1140"
            ),
        }

    @pytest.mark.asyncio
    async def test_keeps_unique_id_and_entity_id_in_step(self):
        """base.py derives unique_id from entity_id, so they must not diverge."""
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _rename_aux_heater_energy_entities(hass, entry)

        for call in ent_reg.async_update_entity.call_args_list:
            assert call.kwargs["new_entity_id"] == call.kwargs["new_unique_id"]

    @pytest.mark.asyncio
    async def test_survives_an_installation_without_these_entities(self):
        """Most units never had either counter enabled; KeyError is normal."""
        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_update_entity.side_effect = KeyError("unknown entity")
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _rename_aux_heater_energy_entities(hass, entry)


# ===========================================================================
# async_migrate_entry
# ===========================================================================


class TestAsyncMigrateEntry:
    @pytest.mark.asyncio
    async def test_already_at_latest_version(self):
        hass = MagicMock()
        entry = _mock_entry(version=CONFIG_ENTRY_VERSION)
        result = await async_migrate_entry(hass, entry)
        assert result is True

    @pytest.mark.asyncio
    async def test_migration_v1_and_v2_do_not_require_a_live_device(self):
        """I10: v1->v2->v3 must be pure data transforms, no device connection."""
        hass = MagicMock()
        hass.config_entries.async_entries.return_value = []
        entry = _mock_entry(version=1)
        entry.data = {CONF_HOST: "1.2.3.4", CONF_PORT: 8889}

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                new_callable=AsyncMock,
                side_effect=ConnectionError("device offline"),
            ) as mock_connect,
            patch(
                "custom_components.luxtronik2._rename_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_cooling_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_curve_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._fix_select_entity_unique_ids",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_aux_heater_energy_entities",
                new_callable=AsyncMock,
            ),
        ):
            result = await async_migrate_entry(hass, entry)

        assert result is True
        mock_connect.assert_not_called()

        v2_call = next(
            call
            for call in hass.config_entries.async_update_entry.call_args_list
            if call.kwargs.get("version") == 2
        )
        assert v2_call.kwargs["data"][CONF_HA_SENSOR_PREFIX] == "luxtronik"
        assert "unique_id" not in v2_call.kwargs

        # v2->v3 must also complete without ever touching the device.
        assert any(
            call.kwargs.get("version") == 3
            for call in hass.config_entries.async_update_entry.call_args_list
        )

    @pytest.mark.asyncio
    async def test_migration_from_v3_to_v4(self):
        hass = MagicMock()
        hass.config_entries.async_entries.return_value = []
        entry = _mock_entry(version=3)
        # Set version to 3 so we migrate 3->4->...->9
        entry.version = 3
        entry.data = {**_ENTRY_DATA}

        with (
            patch(
                "custom_components.luxtronik2._async_update_config_entry",
                new_callable=AsyncMock,
            ) as mock_update,
            patch(
                "custom_components.luxtronik2._rename_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_cooling_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_curve_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._fix_select_entity_unique_ids",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_aux_heater_energy_entities",
                new_callable=AsyncMock,
            ),
        ):
            result = await async_migrate_entry(hass, entry)

        assert result is True
        # Should have been called for versions 4, 5, 6, 7, 8, 9
        assert mock_update.call_count == 7

    @pytest.mark.asyncio
    async def test_migration_v3_adds_prefix(self):
        hass = MagicMock()
        hass.config_entries.async_entries.return_value = []
        entry = _mock_entry(version=3)
        entry.data = {CONF_HOST: "1.2.3.4", CONF_PORT: 8889}

        with (
            patch(
                "custom_components.luxtronik2._async_update_config_entry",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_cooling_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_curve_entities",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._fix_select_entity_unique_ids",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxtronik2._rename_aux_heater_energy_entities",
                new_callable=AsyncMock,
            ),
        ):
            result = await async_migrate_entry(hass, entry)

        assert result is True


# ===========================================================================
# update_listener
# ===========================================================================


class TestUpdateListener:
    @pytest.mark.asyncio
    async def test_reloads_entry(self):
        hass = MagicMock()
        hass.config_entries.async_reload = AsyncMock()
        entry = _mock_entry()
        await update_listener(hass, entry)
        hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)


# ===========================================================================
# async_setup_entry
# ===========================================================================


class TestAsyncSetupEntry:
    @pytest.mark.asyncio
    async def test_raises_config_entry_not_ready_on_failure(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()
        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                new_callable=AsyncMock,
                side_effect=Exception("Connection failed"),
            ),
            pytest.raises(ConfigEntryNotReady),
        ):
            await async_setup_entry(hass, entry)

    @pytest.mark.asyncio
    async def test_successful_setup(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()

        coordinator = MagicMock()
        coordinator.manufacturer = "Alpha Innotec"
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with patch(
            "custom_components.luxtronik2.connect_and_get_coordinator",
            new_callable=AsyncMock,
            return_value=coordinator,
        ):
            result = await async_setup_entry(hass, entry)

        assert result is True
        assert entry.runtime_data == coordinator

    @pytest.mark.asyncio
    async def test_setup_no_manufacturer(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()

        coordinator = MagicMock()
        coordinator.manufacturer = None
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with patch(
            "custom_components.luxtronik2.connect_and_get_coordinator",
            new_callable=AsyncMock,
            return_value=coordinator,
        ):
            result = await async_setup_entry(hass, entry)

        assert result is True
        # Title should start with "Luxtronik @"
        call_args = hass.config_entries.async_update_entry.call_args
        assert "Luxtronik @" in call_args.kwargs.get(
            "title", call_args[1].get("title", "")
        )

    @pytest.mark.asyncio
    async def test_success(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_update_entry = MagicMock()
        hass.services.has_service = MagicMock(return_value=True)
        entry = _mock_entry()
        coord = _mock_coordinator(hass)

        with patch(
            "custom_components.luxtronik2.connect_and_get_coordinator",
            return_value=coord,
        ):
            result = await async_setup_entry(hass, entry)

        assert result is True
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
            entry, PLATFORMS
        )

    @pytest.mark.asyncio
    async def test_resolves_unique_id_lazily_when_missing(self):
        """I10: entries migrated from v1 without a live device get their
        unique_id filled in on first successful connection."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()
        entry.unique_id = None

        coordinator = MagicMock()
        coordinator.manufacturer = "Alpha Innotec"
        coordinator.unique_id = "20230101_0xff"
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with patch(
            "custom_components.luxtronik2.connect_and_get_coordinator",
            new_callable=AsyncMock,
            return_value=coordinator,
        ):
            result = await async_setup_entry(hass, entry)

        assert result is True
        unique_id_calls = [
            call
            for call in hass.config_entries.async_update_entry.call_args_list
            if "unique_id" in call.kwargs
        ]
        assert len(unique_id_calls) == 1
        assert unique_id_calls[0].kwargs["unique_id"] == "20230101_0xff"

    @pytest.mark.asyncio
    async def test_does_not_touch_unique_id_when_already_set(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()
        entry.unique_id = "already_set"

        coordinator = MagicMock()
        coordinator.manufacturer = "Alpha Innotec"
        coordinator.unique_id = "20230101_0xff"
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with patch(
            "custom_components.luxtronik2.connect_and_get_coordinator",
            new_callable=AsyncMock,
            return_value=coordinator,
        ):
            await async_setup_entry(hass, entry)

        unique_id_calls = [
            call
            for call in hass.config_entries.async_update_entry.call_args_list
            if "unique_id" in call.kwargs
        ]
        assert len(unique_id_calls) == 0

    @pytest.mark.asyncio
    async def test_prunes_legacy_devices_after_connect(self):
        """I10 follow-up: legacy device pruning runs from setup, with the
        already-connected coordinator, not from the version migration."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()

        coordinator = MagicMock()
        coordinator.manufacturer = "Alpha Innotec"
        coordinator.async_register_devices = MagicMock()
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                new_callable=AsyncMock,
                return_value=coordinator,
            ),
            patch(
                "custom_components.luxtronik2._async_delete_legacy_devices",
                new_callable=AsyncMock,
            ) as mock_prune,
        ):
            result = await async_setup_entry(hass, entry)

        assert result is True
        # Registration must happen before pruning: pruning compares the
        # registry against `device_infos`, which registration fills in.
        coordinator.async_register_devices.assert_called_once()
        mock_prune.assert_awaited_once_with(hass, entry, coordinator)

    @pytest.mark.asyncio
    async def test_restores_manual_evu2_before_platforms(self):
        """#500: the SmartGrid status must never see the default on a restart."""
        hass = MagicMock()
        order: list[str] = []
        hass.config_entries.async_forward_entry_setups = AsyncMock(
            side_effect=lambda *a: order.append("platforms")
        )
        hass.services.has_service.return_value = False
        entry = _mock_entry()

        coordinator = MagicMock()
        coordinator.manufacturer = "Alpha Innotec"
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.async_restore_evu2_manual = MagicMock(
            side_effect=lambda: order.append("restore")
        )

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                new_callable=AsyncMock,
                return_value=coordinator,
            ),
            patch(
                "custom_components.luxtronik2._async_delete_legacy_devices",
                new_callable=AsyncMock,
            ),
        ):
            await async_setup_entry(hass, entry)

        assert order == ["restore", "platforms"]

    @pytest.mark.asyncio
    async def test_connection_failure_raises_not_ready(self):
        hass = MagicMock()
        entry = _mock_entry()

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                side_effect=ConnectionRefusedError("refused"),
            ),
            pytest.raises(ConfigEntryNotReady),
        ):
            await async_setup_entry(hass, entry)

    @pytest.mark.asyncio
    async def test_title_without_manufacturer(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_update_entry = MagicMock()
        hass.services.has_service = MagicMock(return_value=True)
        entry = _mock_entry()
        coord = _mock_coordinator(hass)
        coord.manufacturer = None

        with patch(
            "custom_components.luxtronik2.connect_and_get_coordinator",
            return_value=coord,
        ):
            await async_setup_entry(hass, entry)

        call_args = hass.config_entries.async_update_entry.call_args
        title = call_args.kwargs.get("title", "")
        assert "Luxtronik @" in title

    @pytest.mark.asyncio
    async def test_connection_failure_creates_repair_issue(self):
        """Connection failure creates a repair issue and raises ConfigEntryNotReady."""
        hass = MagicMock()
        entry = _mock_entry()

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                side_effect=ConnectionRefusedError("refused"),
            ),
            patch("custom_components.luxtronik2.ir.async_create_issue") as mock_create,
            pytest.raises(ConfigEntryNotReady),
        ):
            await async_setup_entry(hass, entry)

        mock_create.assert_called_once()
        call_kwargs = mock_create.call_args[1]
        assert call_kwargs["translation_key"] == "connection_failed"
        assert call_kwargs["severity"].value == "error"
        assert entry.data[CONF_HOST] in call_kwargs["translation_placeholders"]["host"]

    @pytest.mark.asyncio
    async def test_successful_setup_clears_connection_issue(self):
        """Successful setup clears any previous connection failure issue."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = True
        entry = _mock_entry()
        coord = _mock_coordinator(hass)

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                return_value=coord,
            ),
            patch("custom_components.luxtronik2.ir.async_delete_issue") as mock_delete,
        ):
            await async_setup_entry(hass, entry)

        mock_delete.assert_any_call(hass, DOMAIN, f"connection_failed_{entry.entry_id}")

    @pytest.mark.asyncio
    async def test_preserves_existing_matching_title(self):
        """Existing title matching new_title logs already up-to-date message."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_update_entry = MagicMock()
        hass.services.has_service = MagicMock(return_value=True)
        entry = _mock_entry()
        coord = _mock_coordinator(hass)
        coord.manufacturer = "Alpha Innotec"
        entry.data = {
            **entry.data,
            CONF_HOST: "192.168.1.100",
            CONF_PORT: DEFAULT_PORT,
        }
        entry.title = "Alpha Innotec @ 192.168.1.100:8889"

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                return_value=coord,
            ),
            patch("custom_components.luxtronik2.LOGGER") as mock_logger,
        ):
            await async_setup_entry(hass, entry)

        hass.config_entries.async_update_entry.assert_not_called()
        mock_logger.debug.assert_any_call(
            "Config entry title already up-to-date: %s",
            "Alpha Innotec @ 192.168.1.100:8889",
        )

    @pytest.mark.asyncio
    async def test_preserves_user_renamed_title(self):
        """User-renamed title different from new_title is preserved."""
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_update_entry = MagicMock()
        hass.services.has_service = MagicMock(return_value=True)
        entry = _mock_entry()
        coord = _mock_coordinator(hass)
        coord.manufacturer = "Alpha Innotec"
        entry.data = {
            **entry.data,
            CONF_HOST: "192.168.1.100",
            CONF_PORT: DEFAULT_PORT,
        }
        entry.title = "My Custom Heatpump Name"

        with (
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                return_value=coord,
            ),
            patch("custom_components.luxtronik2.LOGGER") as mock_logger,
        ):
            await async_setup_entry(hass, entry)

        hass.config_entries.async_update_entry.assert_not_called()
        mock_logger.debug.assert_any_call(
            "Preserve user-set config entry title: %s", "My Custom Heatpump Name"
        )


# ===========================================================================
# async_unload_entry
# ===========================================================================


class TestAsyncUnloadEntry:
    @pytest.mark.asyncio
    async def test_unload_removes_service_when_last_entry(self):
        hass = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        hass.config_entries.async_entries.return_value = []
        entry = _mock_entry()
        entry.runtime_data = MagicMock()
        entry.runtime_data.async_shutdown = AsyncMock()
        result = await async_unload_entry(hass, entry)
        assert result is True
        hass.services.async_remove.assert_called_once_with(DOMAIN, SERVICE_WRITE)

    @pytest.mark.asyncio
    async def test_unload_keeps_service_when_other_entries_remain(self):
        hass = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        other_entry = MagicMock()
        other_entry.entry_id = "other_entry"
        hass.config_entries.async_entries.return_value = [other_entry]
        entry = _mock_entry()
        entry.runtime_data = MagicMock()
        entry.runtime_data.async_shutdown = AsyncMock()
        result = await async_unload_entry(hass, entry)
        assert result is True
        hass.services.async_remove.assert_not_called()

    @pytest.mark.asyncio
    async def test_unload_success(self):
        hass = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        hass.config_entries.async_entries = MagicMock(return_value=[])
        hass.services.async_remove = MagicMock()
        entry = _mock_entry()
        entry.runtime_data = _mock_coordinator(hass)

        result = await async_unload_entry(hass, entry)

        assert result is True
        entry.runtime_data.async_shutdown.assert_awaited_once()
        hass.services.async_remove.assert_called_once_with(DOMAIN, SERVICE_WRITE)

    @pytest.mark.asyncio
    async def test_unload_with_remaining_entries(self):
        hass = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        other_entry = MagicMock()
        other_entry.entry_id = "other_entry"
        hass.config_entries.async_entries = MagicMock(return_value=[other_entry])
        hass.services.async_remove = MagicMock()
        entry = _mock_entry()
        entry.runtime_data = _mock_coordinator(hass)

        await async_unload_entry(hass, entry)

        hass.services.async_remove.assert_not_called()


# ===========================================================================
# setup_hass_services
# ===========================================================================


class TestSetupHassServices:
    def test_skips_when_already_registered(self):
        hass = MagicMock()
        hass.services.has_service.return_value = True
        entry = _mock_entry()
        setup_hass_services(hass, entry)
        hass.services.async_register.assert_not_called()

    def test_registers_service(self):
        hass = MagicMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()
        setup_hass_services(hass, entry)
        hass.services.async_register.assert_called_once()

    def test_service_already_registered(self):
        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=True)
        entry = _mock_entry()

        setup_hass_services(hass, entry)

        hass.services.async_register.assert_not_called()

    def test_service_registered(self):
        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=False)
        entry = _mock_entry()

        setup_hass_services(hass, entry)

        hass.services.async_register.assert_called_once()


# ===========================================================================
# write_parameter service handler
# ===========================================================================


class TestWriteParameterService:
    @pytest.mark.asyncio
    async def test_write_valid_parameter(self):
        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=False)
        entry = _mock_entry()

        setup_hass_services(hass, entry)
        handler = hass.services.async_register.call_args[0][2]

        from homeassistant.config_entries import ConfigEntryState

        mock_entry = MagicMock()
        mock_entry.state = ConfigEntryState.LOADED
        mock_entry.runtime_data = _mock_coordinator(hass)
        hass.config_entries.async_entries = MagicMock(return_value=[mock_entry])

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
        }

        await handler(service)

        mock_entry.runtime_data.async_write.assert_awaited_once_with(
            "ID_Einst_BWS_akt", 42
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("raw", "expected"), [(-1.5, -1.5), ("-1.5", -1.5)])
    async def test_write_decimal_value_reaches_coordinator_untruncated(
        self, raw, expected
    ):
        """#811: -1.5 on the 0.5 K heating curve offset arrived as -1."""
        from homeassistant.config_entries import ConfigEntryState

        from custom_components.luxtronik2.const import SERVICE_WRITE_SCHEMA

        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=False)
        setup_hass_services(hass, _mock_entry())
        handler = hass.services.async_register.call_args[0][2]

        mock_entry = MagicMock()
        mock_entry.state = ConfigEntryState.LOADED
        mock_entry.runtime_data = _mock_coordinator(hass)
        hass.config_entries.async_entries = MagicMock(return_value=[mock_entry])

        service = MagicMock()
        service.data = SERVICE_WRITE_SCHEMA(
            {ATTR_PARAMETER: "ID_Einst_WK_akt", ATTR_VALUE: raw}
        )

        await handler(service)

        mock_entry.runtime_data.async_write.assert_awaited_once_with(
            "ID_Einst_WK_akt", expected
        )

    @pytest.mark.asyncio
    async def test_write_rejected_parameter(self):
        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=False)
        entry = _mock_entry()

        setup_hass_services(hass, entry)
        handler = hass.services.async_register.call_args[0][2]

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Forbidden_param",
            ATTR_VALUE: "42",
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await handler(service)
        assert exc_info.value.translation_key == "parameter_not_writable"
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_placeholders == {
            "parameter": "ID_Forbidden_param",
            "prefixes": ", ".join(WRITABLE_PARAMETER_PREFIXES),
        }

    @pytest.mark.asyncio
    async def test_write_invalid_parameter_name(self):
        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=False)
        entry = _mock_entry()

        setup_hass_services(hass, entry)
        handler = hass.services.async_register.call_args[0][2]

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: None,
            ATTR_VALUE: "42",
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await handler(service)
        assert exc_info.value.translation_key == "invalid_parameter_name"
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_placeholders == {"parameter": "None"}


# ===========================================================================
# write_parameter service handler - multi config entry target selection
# ===========================================================================


def _mock_loaded_config_entry(entry_id: str, hass) -> MagicMock:
    """Build a MagicMock config entry that looks LOADED with runtime_data."""
    from homeassistant.config_entries import ConfigEntryState

    entry = MagicMock()
    entry.entry_id = entry_id
    entry.domain = DOMAIN
    entry.state = ConfigEntryState.LOADED
    entry.runtime_data = _mock_coordinator(hass)
    return entry


class TestWriteParameterServiceTargetSelection:
    """The write service must target a specific config entry when several
    heat pumps (config entries) are loaded, instead of silently picking the
    first one returned by hass.config_entries.async_entries()."""

    def _setup(self):
        hass = MagicMock()
        hass.services.has_service = MagicMock(return_value=False)
        entry = _mock_entry()
        setup_hass_services(hass, entry)
        handler = hass.services.async_register.call_args[0][2]
        return hass, handler

    @staticmethod
    def _patch_device_lookup(result):
        """Make HA's single-owner device lookup return `result`."""
        return patch(
            "custom_components.luxtronik2.dr.async_get_device_and_config_entry_for_domain",
            return_value=result,
        )

    @pytest.mark.asyncio
    async def test_write_multi_entry_with_config_entry_id_targets_correct_entry(self):
        """A config_entry_id target must select that exact entry, even when
        it is not first in hass.config_entries.async_entries()."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        entry_2 = _mock_loaded_config_entry("entry_2", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1, entry_2])
        hass.config_entries.async_get_entry = MagicMock(
            side_effect=lambda eid: {"entry_1": entry_1, "entry_2": entry_2}.get(eid)
        )

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_CONFIG_ENTRY_ID: "entry_2",
        }

        await handler(service)

        entry_2.runtime_data.async_write.assert_awaited_once_with(
            "ID_Einst_BWS_akt", 42
        )
        entry_1.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_multi_entry_with_device_id_targets_correct_entry(self):
        """A device_id target must be resolved via the device registry to the
        config entry that owns that device, then write to that entry only."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        entry_2 = _mock_loaded_config_entry("entry_2", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1, entry_2])
        hass.config_entries.async_get_entry = MagicMock(
            side_effect=lambda eid: {"entry_1": entry_1, "entry_2": entry_2}.get(eid)
        )

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_DEVICE_ID: "device_xyz",
        }

        with self._patch_device_lookup((MagicMock(), entry_2)) as lookup:
            await handler(service)

        lookup.assert_called_once_with(hass, "device_xyz", domain=DOMAIN)
        entry_2.runtime_data.async_write.assert_awaited_once_with(
            "ID_Einst_BWS_akt", 42
        )
        entry_1.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_multi_entry_no_target_raises_ambiguous(self):
        """With no device_id/config_entry_id and more than one loaded entry,
        the service must refuse to guess and raise instead of silently
        writing to whichever entry happens to come first."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        entry_2 = _mock_loaded_config_entry("entry_2", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1, entry_2])

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await handler(service)

        assert exc_info.value.translation_key == "ambiguous_write_target"
        assert exc_info.value.translation_domain == DOMAIN
        entry_1.runtime_data.async_write.assert_not_awaited()
        entry_2.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_no_target_single_entry_still_works(self):
        """Backward compatibility: a single-heat-pump setup with no explicit
        target must keep working exactly as before."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1])

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
        }

        await handler(service)

        entry_1.runtime_data.async_write.assert_awaited_once_with(
            "ID_Einst_BWS_akt", 42
        )

    @pytest.mark.asyncio
    async def test_write_unknown_device_id_raises(self):
        """A device_id that does not resolve to any known device must raise,
        not silently fall through to writing the wrong entry."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1])
        hass.config_entries.async_get_entry = MagicMock(
            side_effect=lambda eid: {"entry_1": entry_1}.get(eid)
        )

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_DEVICE_ID: "does_not_exist",
        }

        with (
            self._patch_device_lookup((None, None)),
            pytest.raises(ServiceValidationError) as exc_info,
        ):
            await handler(service)

        assert exc_info.value.translation_key == "invalid_write_target"
        assert exc_info.value.translation_domain == DOMAIN
        entry_1.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_device_id_from_other_integration_raises(self):
        """A device_id belonging to a device from a different integration
        (not a Luxtronik config entry) must raise, not fall back to picking
        an arbitrary Luxtronik entry."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1])

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_DEVICE_ID: "device_of_other_integration",
        }

        # The helper reports a device it found but no luxtronik2 entry owns
        # as (device, None) - not as an exception.
        with (
            self._patch_device_lookup((MagicMock(), None)),
            pytest.raises(ServiceValidationError) as exc_info,
        ):
            await handler(service)

        assert exc_info.value.translation_key == "invalid_write_target"
        assert exc_info.value.translation_domain == DOMAIN
        entry_1.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_unknown_config_entry_id_raises(self):
        """A config_entry_id that does not resolve to a loaded Luxtronik
        entry must raise rather than silently targeting a different entry."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1])
        hass.config_entries.async_get_entry = MagicMock(return_value=None)

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_CONFIG_ENTRY_ID: "does_not_exist",
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await handler(service)

        assert exc_info.value.translation_key == "invalid_write_target"
        assert exc_info.value.translation_domain == DOMAIN
        entry_1.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_config_entry_id_not_loaded_raises(self):
        """A config_entry_id that belongs to this integration but whose entry
        is not currently loaded (e.g. disabled, failed setup) must raise
        rather than write through a coordinator that may not exist."""
        hass, handler = self._setup()

        from homeassistant.config_entries import ConfigEntryState

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1])

        unloaded_entry = MagicMock()
        unloaded_entry.entry_id = "entry_unloaded"
        unloaded_entry.domain = DOMAIN
        unloaded_entry.state = ConfigEntryState.NOT_LOADED
        del unloaded_entry.runtime_data

        hass.config_entries.async_get_entry = MagicMock(
            side_effect=lambda eid: {
                "entry_1": entry_1,
                "entry_unloaded": unloaded_entry,
            }.get(eid)
        )

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_CONFIG_ENTRY_ID: "entry_unloaded",
        }

        with pytest.raises(ServiceValidationError) as exc_info:
            await handler(service)

        assert exc_info.value.translation_key == "invalid_write_target"
        assert exc_info.value.translation_domain == DOMAIN
        entry_1.runtime_data.async_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_write_device_id_takes_precedence_over_config_entry_id(self):
        """When both device_id and config_entry_id are given, device_id wins
        (documented precedence) rather than the two silently disagreeing."""
        hass, handler = self._setup()

        entry_1 = _mock_loaded_config_entry("entry_1", hass)
        entry_2 = _mock_loaded_config_entry("entry_2", hass)
        hass.config_entries.async_entries = MagicMock(return_value=[entry_1, entry_2])
        hass.config_entries.async_get_entry = MagicMock(
            side_effect=lambda eid: {"entry_1": entry_1, "entry_2": entry_2}.get(eid)
        )

        service = MagicMock()
        service.data = {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: "42",
            ATTR_DEVICE_ID: "device_xyz",
            ATTR_CONFIG_ENTRY_ID: "entry_1",
        }

        with self._patch_device_lookup((MagicMock(), entry_2)):
            await handler(service)

        entry_2.runtime_data.async_write.assert_awaited_once_with(
            "ID_Einst_BWS_akt", 42
        )
        entry_1.runtime_data.async_write.assert_not_awaited()


# ===========================================================================
# _async_remove_legacy_smart_grid_switch
# ===========================================================================


class TestRemoveLegacySmartGridSwitch:
    """P1030 became a select, so its switch entity has to go (#500/#669).

    Left behind, HA restores it as an unavailable entity with no name, and
    any automation still calling switch.turn_on on it fails silently.
    """

    @pytest.mark.asyncio
    async def test_removes_the_switch_entity(self):
        from custom_components.luxtronik2 import _async_remove_legacy_smart_grid_switch

        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = "switch.luxtronik2_smartgrid"
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_legacy_smart_grid_switch(hass, entry)
        ent_reg.async_get_entity_id.assert_called_once_with(
            "switch", DOMAIN, "switch.luxtronik2_smartgrid"
        )
        ent_reg.async_remove.assert_called_once_with("switch.luxtronik2_smartgrid")

    @pytest.mark.asyncio
    async def test_does_nothing_when_the_switch_was_never_registered(self):
        from custom_components.luxtronik2 import _async_remove_legacy_smart_grid_switch

        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_legacy_smart_grid_switch(hass, entry)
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

    @pytest.mark.asyncio
    async def test_removes_both_sensor_entities(self):
        from custom_components.luxtronik2 import (
            _async_remove_efficiency_pump_percentage_sensors,
        )

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda platform, domain, uid: (
            self._UNIQUE_IDS.get(uid)
            if (platform, domain) == ("sensor", DOMAIN)
            else None
        )
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_efficiency_pump_percentage_sensors(
                MagicMock(), _mock_entry()
            )
        assert sorted(c.args[0] for c in ent_reg.async_remove.call_args_list) == [
            "sensor.a",
            "sensor.b",
        ]

    @pytest.mark.asyncio
    async def test_does_nothing_when_never_registered(self):
        from custom_components.luxtronik2 import (
            _async_remove_efficiency_pump_percentage_sensors,
        )

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_efficiency_pump_percentage_sensors(
                MagicMock(), _mock_entry()
            )
        ent_reg.async_remove.assert_not_called()


# ===========================================================================
# _async_remove_withdrawn_ventilation_schedule_entities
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

    @pytest.mark.asyncio
    async def test_removes_every_registered_block(self):
        from custom_components.luxtronik2 import (
            _async_remove_withdrawn_ventilation_schedule_entities,
        )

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
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_withdrawn_ventilation_schedule_entities(hass, entry)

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

    @pytest.mark.asyncio
    async def test_does_nothing_without_a_module(self):
        from custom_components.luxtronik2 import (
            _async_remove_withdrawn_ventilation_schedule_entities,
        )

        hass = MagicMock()
        entry = _mock_entry()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_withdrawn_ventilation_schedule_entities(hass, entry)
        ent_reg.async_remove.assert_not_called()


# ===========================================================================
# _async_remove_unconfigured_mixing_circuit_entities
# ===========================================================================


def _mk_unique_ids(circuit: int, *, heating: bool, flow: bool) -> set[str]:
    ids: set[str] = set()
    if heating:
        ids |= {
            f"number.luxtronik2_heating_curve_circuit{circuit}_{part}_temperature"
            for part in ("end", "parallel_shift", "night")
        }
        ids.add(f"select.luxtronik2_heating_mode_mk{circuit}")
    if flow:
        ids |= {
            f"sensor.luxtronik2_flow_in_circuit{circuit}_temperature",
            f"sensor.luxtronik2_flow_in_circuit{circuit}_target_temperature",
        }
    return ids


_ALL_MK_UNIQUE_IDS = set().union(
    *(_mk_unique_ids(n, heating=True, flow=True) for n in (1, 2, 3))
)


class TestRemoveUnconfiguredMixingCircuitEntities:
    """A mixing circuit's entities go once its type says it is not configured.

    Until the circuit type gated them, the curves, mode selects and flow
    sensors of all three circuits were created on every heat pump; MK2 heats
    on only 2 of the 39 in the diagnostics corpus. The gate stops creating
    them, but existing registry entries would linger as "no longer provided"
    on the heating device - the clutter the gate is meant to remove (#880).
    """

    _MK_TYPES = ("ID_Einst_MK1Typ_akt", "ID_Einst_MK2Typ_akt", "ID_Einst_MK3Typ_akt")

    @classmethod
    def _coordinator(cls, types, *, missing=()):
        parameters = {
            **{
                name: value
                for name, value in zip(cls._MK_TYPES, types, strict=True)
                if value is not None
            },
            **{
                f"ID_Einst_HzMK{n}{part}_akt": 30.0
                for n in (1, 2, 3)
                for part in ("E", "ANH", "ABS")
            },
            **{f"ID_Ba_Hz_MK{n}_akt": 0 for n in (1, 2, 3)},
            "ID_Sollwert_KuCft1_akt": 20.0,
        }
        calculations = {
            **{f"ID_WEB_Temperatur_TFB{n}": 25.0 for n in (1, 2, 3)},
            **{f"ID_WEB_Sollwert_TVL_MK{n}": 30.0 for n in (1, 2, 3)},
        }
        for name in missing:
            parameters.pop(name, None)
            calculations.pop(name, None)
        hass = MagicMock()
        client = MagicMock()
        data = make_coordinator_data(parameters=parameters, calculations=calculations)
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=hass,
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )
        coord.data = data
        return coord

    @staticmethod
    async def _removed(coord, registered) -> set[str]:
        from custom_components.luxtronik2 import (
            _async_remove_unconfigured_mixing_circuit_entities,
        )

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_unconfigured_mixing_circuit_entities(
                MagicMock(), _mock_entry(), coord
            )
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    @pytest.mark.asyncio
    async def test_removes_every_entity_of_unconfigured_circuits(self):
        coord = self._coordinator((0, 0, 0))
        assert await self._removed(coord, _ALL_MK_UNIQUE_IDS) == _ALL_MK_UNIQUE_IDS

    @pytest.mark.asyncio
    async def test_keeps_the_flow_sensors_of_a_cooling_circuit(self):
        coord = self._coordinator((3, 0, 0))
        removed = await self._removed(coord, _ALL_MK_UNIQUE_IDS)
        assert removed == _ALL_MK_UNIQUE_IDS - _mk_unique_ids(
            1, heating=False, flow=True
        )

    @pytest.mark.asyncio
    async def test_keeps_heating_circuits(self):
        coord = self._coordinator((1, 2, 4))
        assert await self._removed(coord, _ALL_MK_UNIQUE_IDS) == set()

    @pytest.mark.asyncio
    async def test_keeps_a_circuit_whose_type_is_not_returned(self):
        # Removing drops the user's name, area and labels: without the type
        # the circuit is not established as unconfigured.
        coord = self._coordinator((None, 0, 0))
        removed = await self._removed(coord, _ALL_MK_UNIQUE_IDS)
        assert removed == _ALL_MK_UNIQUE_IDS - _mk_unique_ids(
            1, heating=True, flow=True
        )

    @pytest.mark.asyncio
    async def test_keeps_an_entity_whose_own_register_is_not_returned(self):
        # On a configured circuit the gate also says no when the entity's own
        # register is missing; that is no reason to delete the entry.
        coord = self._coordinator((1, 1, 1), missing=("ID_WEB_Temperatur_TFB1",))
        assert await self._removed(coord, _ALL_MK_UNIQUE_IDS) == set()

    @pytest.mark.asyncio
    async def test_leaves_the_cooling_targets_alone(self):
        coord = self._coordinator((0, 0, 0))
        target = "number.luxtronik2_cooling_target_temperature_mk1"
        assert await self._removed(coord, {target}) == set()

    @pytest.mark.asyncio
    async def test_logs_only_the_entities_it_removed(self, caplog):
        coord = self._coordinator((1, 1, 0))
        caplog.clear()
        with caplog.at_level("INFO", logger="custom_components.luxtronik2"):
            removed = await self._removed(coord, _ALL_MK_UNIQUE_IDS)
        assert removed == _mk_unique_ids(3, heating=True, flow=True)
        assert sorted(r.getMessage() for r in caplog.records) == sorted(
            f"Removed {entity_id} - its mixing circuit is not configured"
            for entity_id in removed
        )


# ===========================================================================
# _async_remove_charging_pump_circulation_sensor
# ===========================================================================


class TestRemoveChargingPumpCirculationSensor:
    """The circulation pump sensor goes where P0085 says charging pump (#880).

    It read the same output as dhw_charging_pump there, disabled by default.
    """

    _SENSOR = "binary_sensor.luxtronik2_dhw_circulation_pump"
    _CHARGING = "binary_sensor.luxtronik2_dhw_charging_pump"

    @staticmethod
    def _coordinator(p0085):
        parameters = {} if p0085 is None else {"ID_Einst_BWZIP_akt": p0085}
        client = MagicMock()
        data = make_coordinator_data(parameters=parameters)
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=MagicMock(),
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )
        coord.data = data
        return coord

    @staticmethod
    async def _removed(coord, registered) -> set[str]:
        from custom_components.luxtronik2 import (
            _async_remove_charging_pump_circulation_sensor,
        )

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_charging_pump_circulation_sensor(
                MagicMock(), _mock_entry(), coord
            )
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    @pytest.mark.asyncio
    async def test_removes_the_sensor_when_p0085_is_charging_pump(self):
        assert await self._removed(self._coordinator(1), {self._SENSOR}) == {
            self._SENSOR
        }

    @pytest.mark.asyncio
    async def test_keeps_the_sensor_on_a_circulation_unit(self):
        assert await self._removed(self._coordinator(0), {self._SENSOR}) == set()

    @pytest.mark.asyncio
    async def test_keeps_the_sensor_when_p0085_is_not_returned(self):
        assert await self._removed(self._coordinator(None), {self._SENSOR}) == set()

    @pytest.mark.asyncio
    async def test_leaves_dhw_charging_pump_alone(self):
        assert await self._removed(self._coordinator(1), {self._CHARGING}) == set()

    @pytest.mark.asyncio
    async def test_nothing_to_remove_when_the_sensor_is_not_registered(self):
        assert await self._removed(self._coordinator(1), set()) == set()


# ===========================================================================
# _async_remove_unsupported_entities
# ===========================================================================

# The leftovers reported on an LD7 (V2.89.0), whose parameter block ends at
# 1156 (#880). The entity ids are the unique ids.
_POWER_LIMIT_UNIQUE_IDS = {
    "number.luxtronik2_electrical_power_limitation_value",
    "switch.luxtronik2_electrical_power_limitation_switch",
    "switch.luxtronik2_thermal_power_limitation_switch",
    "number.luxtronik2_thermal_power_limitation_heating",
    "number.luxtronik2_thermal_power_limitation_water",
    "number.luxtronik2_thermal_power_limitation_cooling",
}
_SILENT_MODE_UNIQUE_ID = "switch.luxtronik2_silent_mode"
_KEPT_UNIQUE_ID = "switch.luxtronik2_heating"


class TestRemoveUnsupportedEntities:
    """Entities a heat pump can never have go from the registry (#880).

    Before 2026.08.11 the power and thermal output limitation entities were
    created on every unit, also where the controller's parameter block ends
    before their registers; Silent Mode is air-inverter only. Their entries
    would sit on "unavailable" for good.
    """

    _POWER_LIMIT_PARAMETERS = (
        "POWER_LIMIT_SWITCH",
        "ELECTRICAL_POWER_LIMIT_VALUE",
        "THERMAL_POWER_LIMIT_SWITCH",
        "THERMAL_POWER_LIMIT_HEATING",
        "THERMAL_POWER_LIMIT_WATER",
        "THERMAL_POWER_LIMIT_COOLING",
    )

    @pytest.fixture(autouse=True)
    def _tiny_upstream_range(self, monkeypatch):
        # FakeSensorGroup indexes by insertion order: with upstream ending at
        # index 1, the power limitation registers added after it are the only
        # ones a short block can leave out.
        monkeypatch.setattr(
            "custom_components.luxtronik2.common.UPSTREAM_MAX_DEFINED_INDEX",
            {"parameters": 1, "calculations": 1, "visibilities": 1},
        )

    @classmethod
    def _coordinator(cls, model, *, short_block=True, record_count=True):
        parameters = {
            "ID_Ba_Hz_akt": "Automatic",
            "SILENT_MODE": "off",
            **dict.fromkeys(cls._POWER_LIMIT_PARAMETERS, 0),
        }
        calculations = {} if model is None else {"ID_WEB_Code_WP_akt": model}
        count = 2 if short_block else len(parameters)
        hass = MagicMock()
        client = MagicMock()
        data = make_coordinator_data(
            parameters=parameters,
            calculations=calculations,
            parameters_parsed_count=count if record_count else None,
        )
        client.parameters = data.parameters
        client.calculations = data.calculations
        client.visibilities = data.visibilities
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=hass,
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )
        coord.data = data
        return coord

    @staticmethod
    async def _removed(coord, registered) -> set[str]:
        from custom_components.luxtronik2 import _async_remove_unsupported_entities

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_unsupported_entities(MagicMock(), _mock_entry(), coord)
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    _REGISTERED = _POWER_LIMIT_UNIQUE_IDS | {_SILENT_MODE_UNIQUE_ID, _KEPT_UNIQUE_ID}

    @pytest.mark.asyncio
    async def test_removes_the_reported_ld7_leftovers(self):
        coord = self._coordinator("LD7")
        assert await self._removed(coord, self._REGISTERED) == (
            _POWER_LIMIT_UNIQUE_IDS | {_SILENT_MODE_UNIQUE_ID}
        )

    @pytest.mark.asyncio
    async def test_keeps_everything_on_a_full_block_air_inverter(self):
        coord = self._coordinator("LP8V", short_block=False)
        assert await self._removed(coord, self._REGISTERED) == set()

    @pytest.mark.asyncio
    async def test_keeps_everything_without_evidence(self):
        # Removing drops the user's name, area and labels: an unknown block
        # length or model is no reason to.
        coord = self._coordinator(None, record_count=False)
        assert await self._removed(coord, self._REGISTERED) == set()

    @pytest.mark.asyncio
    async def test_keeps_a_key_whose_other_description_is_in_the_block(self):
        # Two descriptions of one key (the dhw_target_temperature shape): one
        # past the block, one inside it. The entity may still come from the
        # second, so its entry stays.
        from custom_components.luxtronik2.const import LuxParameter as LP
        from custom_components.luxtronik2.model import LuxtronikSwitchDescription

        coord = self._coordinator("LD7")
        split = [
            LuxtronikSwitchDescription(
                key=SK.HEATING, luxtronik_key=LP.P1158_POWER_LIMIT_SWITCH
            ),
            LuxtronikSwitchDescription(
                key=SK.HEATING, luxtronik_key=LP.P0003_MODE_HEATING
            ),
        ]
        with patch("custom_components.luxtronik2.SWITCHES", split):
            assert await self._removed(coord, {_KEPT_UNIQUE_ID}) == set()
            del split[1]
            assert await self._removed(coord, {_KEPT_UNIQUE_ID}) == {_KEPT_UNIQUE_ID}

    @pytest.mark.asyncio
    async def test_logs_why(self, caplog):
        coord = self._coordinator("LD7")
        caplog.clear()
        with caplog.at_level("INFO", logger="custom_components.luxtronik2"):
            await self._removed(
                coord,
                {
                    _SILENT_MODE_UNIQUE_ID,
                    "switch.luxtronik2_thermal_power_limitation_switch",
                },
            )
        assert sorted(r.getMessage() for r in caplog.records) == [
            f"Removed {_SILENT_MODE_UNIQUE_ID} - this heat pump model does not "
            "support it",
            "Removed switch.luxtronik2_thermal_power_limitation_switch - this "
            "controller does not provide its register",
        ]


# ===========================================================================
# _async_remove_undetected_solar_entities
# ===========================================================================


class TestRemoveUndetectedSolarEntities:
    """Phantom solar entities are removed once solar is no longer detected (#820).

    Until 2026.10 the solar heuristic fired on 19 of the 33 heat pumps in the
    diagnostics corpus. With the heuristic fixed those entities are no longer
    created, but their registry entries would linger as "no longer provided",
    and on a unit without hot water the DHW device would stay behind holding
    nothing.
    """

    _SOLAR_UNIQUE_IDS = {
        ("binary_sensor", "binary_sensor.luxtronik2_solar_pump"),
        ("number", "number.luxtronik2_solar_pump_on_difference_temperature"),
        ("number", "number.luxtronik2_solar_pump_off_difference_temperature"),
        (
            "number",
            "number.luxtronik2_solar_pump_off_max_difference_temperature_boiler",
        ),
        ("number", "number.luxtronik2_solar_pump_max_temperature_collector"),
        ("sensor", "sensor.luxtronik2_solar_collector_temperature"),
        ("sensor", "sensor.luxtronik2_solar_buffer_temperature"),
        ("sensor", "sensor.luxtronik2_operation_hours_solar"),
    }

    @staticmethod
    def _coordinator(*, has_solar, has_domestic_water):
        coord = MagicMock()
        coord.has_solar = has_solar
        coord.has_domestic_water = has_domestic_water
        coord.device_identifiers.side_effect = lambda key: (
            {(DOMAIN, "dhw")} if key is DeviceKey.domestic_water else set()
        )
        return coord

    @staticmethod
    def _registries(registered, remaining_on_device=()):
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        dev_reg = MagicMock()
        dev_reg.async_get_device_by_identifier.return_value = MagicMock(
            id="dhw_device_id"
        )
        return ent_reg, dev_reg, list(remaining_on_device)

    async def _run(self, coord, ent_reg, dev_reg, remaining):
        from custom_components.luxtronik2 import (
            _async_remove_undetected_solar_entities,
        )

        with (
            patch("custom_components.luxtronik2.async_get", return_value=ent_reg),
            patch("custom_components.luxtronik2.dr.async_get", return_value=dev_reg),
            patch(
                "custom_components.luxtronik2.async_entries_for_device",
                return_value=remaining,
            ) as entries_for_device,
        ):
            await _async_remove_undetected_solar_entities(
                MagicMock(), _mock_entry(), coord
            )
        return entries_for_device

    @pytest.mark.asyncio
    async def test_removes_every_registered_solar_entity(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=True)
        registered = {
            "sensor.luxtronik2_solar_buffer_temperature",
            "binary_sensor.luxtronik2_solar_pump",
        }
        ent_reg, dev_reg, remaining = self._registries(registered)

        await self._run(coord, ent_reg, dev_reg, remaining)

        looked_up = {
            (c.args[0], c.args[2]) for c in ent_reg.async_get_entity_id.call_args_list
        }
        assert looked_up == self._SOLAR_UNIQUE_IDS
        assert all(
            c.args[1] == DOMAIN for c in ent_reg.async_get_entity_id.call_args_list
        )
        removed = {c.args[0] for c in ent_reg.async_remove.call_args_list}
        assert removed == registered

    @pytest.mark.asyncio
    async def test_keeps_everything_when_solar_is_detected(self):
        coord = self._coordinator(has_solar=True, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(
            {"sensor.luxtronik2_solar_buffer_temperature"}
        )

        await self._run(coord, ent_reg, dev_reg, remaining)

        ent_reg.async_remove.assert_not_called()
        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_keeps_everything_when_the_solar_flag_is_not_returned(self):
        # Every corpus unit returns V0250, so a controller that does not has
        # an unknown register layout: "no solar" is not established there.
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        coord.get_value.side_effect = lambda key: (
            None if key == "visibilities.ID_Visi_Solar" else 0
        )
        ent_reg, dev_reg, remaining = self._registries(
            {"sensor.luxtronik2_solar_buffer_temperature"}
        )

        await self._run(coord, ent_reg, dev_reg, remaining)

        coord.get_value.assert_any_call("visibilities.ID_Visi_Solar")
        ent_reg.async_remove.assert_not_called()
        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_removes_the_emptied_dhw_device_without_hot_water(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(
            {"sensor.luxtronik2_solar_buffer_temperature"}
        )

        entries_for_device = await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_get_device_by_identifier.assert_called_once_with(
            (DOMAIN, "dhw"), "test_entry_id"
        )
        entries_for_device.assert_called_once_with(
            ent_reg, "dhw_device_id", include_disabled_entities=True
        )
        dev_reg.async_remove_device.assert_called_once_with("dhw_device_id")

    @pytest.mark.asyncio
    async def test_logs_the_removed_dhw_device(self, caplog):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(set())

        with caplog.at_level("INFO", logger="custom_components.luxtronik2"):
            await self._run(coord, ent_reg, dev_reg, remaining)

        assert [r.getMessage() for r in caplog.records] == [
            "Removed the empty hot water device - no hot water detected"
        ]

    @pytest.mark.asyncio
    async def test_keeps_the_dhw_device_while_entities_remain_on_it(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(
            set(), remaining_on_device=[MagicMock()]
        )

        await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_keeps_the_dhw_device_with_hot_water(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=True)
        ent_reg, dev_reg, remaining = self._registries(set())

        await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_get_device_by_identifier.assert_not_called()
        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_tolerates_an_unregistered_dhw_device(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(set())
        dev_reg.async_get_device_by_identifier.return_value = None

        entries_for_device = await self._run(coord, ent_reg, dev_reg, remaining)

        entries_for_device.assert_not_called()
        dev_reg.async_remove_device.assert_not_called()


# ===========================================================================
# Home Assistant version guard (#799)
# ===========================================================================


_MIN_MAJOR, _MIN_MINOR = MIN_HA_VERSION
_REQUIRES_PATTERN = rf"{_MIN_MAJOR}\.{_MIN_MINOR} or newer"


class TestRemoveReplacedCompressorFrequency:
    """2026.11.15 created the Hz compressor sensor on every inverter; air
    inverters now get the rpm one instead, so their Hz entity is removed rather
    than left as "no longer provided" (#863). Runs on real gates, so the
    removal can only happen where the rpm replacement is created."""

    _UNIQUE_ID = "sensor.luxtronik2_pump_frequency"

    @pytest.mark.parametrize(
        ("model", "max_frequency", "medium", "removed"),
        [
            # Air inverter (LD9V, #863): the rpm sensor replaces it.
            ("LD9V", 105, 2, True),
            # Brine inverter: keeps its Hz sensor.
            ("MSW2-9S", 118, 0, False),
            # Fixed-speed unit: no replacement, so nothing is touched.
            ("LD5", 0, 2, False),
        ],
    )
    @pytest.mark.asyncio
    async def test_removes_only_where_the_rpm_sensor_replaces_it(
        self, model, max_frequency, medium, removed
    ):
        from custom_components.luxtronik2 import (
            _async_remove_replaced_compressor_frequency,
        )
        from tests.test_coordinator import _make_coordinator

        coord = _make_coordinator(
            calculations={
                "ID_WEB_Freq_VD": 0,
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_Freq_VD_Max": max_frequency,
            },
            parameters={"ID_Einst_Medium_Waermequelle": medium},
        )
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            "sensor.heat_pump_compressor_frequency" if uid == self._UNIQUE_ID else None
        )

        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_replaced_compressor_frequency(
                MagicMock(), _mock_entry(), coord
            )

        if removed:
            ent_reg.async_get_entity_id.assert_called_once_with(
                "sensor", DOMAIN, self._UNIQUE_ID
            )
            ent_reg.async_remove.assert_called_once_with(
                "sensor.heat_pump_compressor_frequency"
            )
        else:
            ent_reg.async_remove.assert_not_called()

    @pytest.mark.asyncio
    async def test_nothing_to_remove_when_never_registered(self):
        from custom_components.luxtronik2 import (
            _async_remove_replaced_compressor_frequency,
        )
        from tests.test_coordinator import _make_coordinator

        coord = _make_coordinator(
            calculations={"ID_WEB_Freq_VD": 0, "ID_WEB_Freq_VD_Max": 105},
            parameters={"ID_Einst_Medium_Waermequelle": 2},
        )
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None

        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_replaced_compressor_frequency(
                MagicMock(), _mock_entry(), coord
            )

        ent_reg.async_remove.assert_not_called()


class TestRemoveUnsupportedFanSpeed:
    """2026.11.18 created the rpm fan sensor on every air inverter. On an LD9V
    the register is the fan's control signal in volts, which now has its own
    sensor, so the rpm entity is removed there (#874): both `fan_speed`
    descriptions fail their model condition. Every other air inverter keeps
    it, because one of the two still holds - the cleanup decides per key."""

    _UNIQUE_ID = "sensor.luxtronik2_fan_speed"

    @pytest.mark.parametrize(
        ("model", "removed"),
        [
            ("LD9V", True),
            # rpm, enabled (LP11V) or disabled (LW SEC): the entity stays.
            ("LP11V", False),
            ("LW SEC", False),
            # Unknown model code: nothing is created, so nothing is touched.
            (None, False),
        ],
    )
    @pytest.mark.asyncio
    async def test_removes_only_where_no_fan_speed_description_applies(
        self, model, removed
    ):
        from custom_components.luxtronik2 import _async_remove_unsupported_entities
        from tests.test_coordinator import _make_coordinator

        coord = _make_coordinator(
            calculations={
                "ID_WEB_HZIO_VEN": 59,
                "ID_WEB_Code_WP_akt": model,
                "ID_WEB_Freq_VD_Max": 105,
            },
            parameters={"ID_Einst_Medium_Waermequelle": 2},
        )
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            "sensor.heat_pump_fan_speed" if uid == self._UNIQUE_ID else None
        )

        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_unsupported_entities(MagicMock(), _mock_entry(), coord)

        if removed:
            ent_reg.async_remove.assert_called_once_with("sensor.heat_pump_fan_speed")
        else:
            ent_reg.async_remove.assert_not_called()


# ===========================================================================
# _async_remove_disabled_group_entities
# ===========================================================================


class TestRemoveDisabledGroupEntities:
    """Switching a group off in the options dialog removes its entities
    from the registry (#880), so they don't linger as "no longer
    provided" after the reload. The timer program selectors are not part
    of any group and stay."""

    @staticmethod
    async def _removed(entry, registered) -> set[str]:
        from custom_components.luxtronik2 import (
            _async_remove_disabled_group_entities,
        )

        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        with patch("custom_components.luxtronik2.async_get", return_value=ent_reg):
            await _async_remove_disabled_group_entities(MagicMock(), entry)
        return {c.args[0] for c in ent_reg.async_remove.call_args_list}

    @staticmethod
    def _entry_with_options(options):
        entry = _mock_entry()
        entry.options = options
        return entry

    @pytest.mark.asyncio
    async def test_removes_schedule_entities_of_switched_off_group(self):
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        dhw_keys = {
            d.key
            for d in TIMER_SCHEDULE_ENTITIES
            if d.device_key == DeviceKey.domestic_water
        }
        assert dhw_keys
        registered = {f"text.luxtronik2_{key}" for key in dhw_keys} | {
            "text.luxtronik2_timer_heating_schedule_week"
        }
        entry = self._entry_with_options({CONF_GROUP_TIMER_SCHEDULE_DHW: False})
        removed = await self._removed(entry, registered)
        assert removed == {f"text.luxtronik2_{key}" for key in dhw_keys}

    @pytest.mark.asyncio
    async def test_removes_away_dates_of_switched_off_group(self):
        registered = {
            "date.luxtronik2_away_dhw_startdate",
            "date.luxtronik2_away_dhw_enddate",
            "date.luxtronik2_away_heating_startdate",
            "date.luxtronik2_away_heating_enddate",
        }
        entry = self._entry_with_options({CONF_GROUP_AWAY_DATES_DHW: False})
        removed = await self._removed(entry, registered)
        assert removed == {
            "date.luxtronik2_away_dhw_startdate",
            "date.luxtronik2_away_dhw_enddate",
        }

    @pytest.mark.asyncio
    async def test_keeps_everything_when_all_groups_on(self):
        from custom_components.luxtronik2.date_entities_predefined import (
            CALENDAR_ENTITIES,
        )
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        registered = {f"text.luxtronik2_{d.key}" for d in TIMER_SCHEDULE_ENTITIES} | {
            f"date.luxtronik2_{d.key}" for d in CALENDAR_ENTITIES
        }
        entry = self._entry_with_options(dict.fromkeys(GROUP_OPTION_KEYS, True))
        assert await self._removed(entry, registered) == set()

    @pytest.mark.asyncio
    async def test_keeps_everything_when_options_are_absent(self):
        """Entries created before the group switches exist (#880) lose
        nothing."""
        from custom_components.luxtronik2.date_entities_predefined import (
            CALENDAR_ENTITIES,
        )
        from custom_components.luxtronik2.timer_schedule_entities_predefined import (
            TIMER_SCHEDULE_ENTITIES,
        )

        registered = {f"text.luxtronik2_{d.key}" for d in TIMER_SCHEDULE_ENTITIES} | {
            f"date.luxtronik2_{d.key}" for d in CALENDAR_ENTITIES
        }
        assert await self._removed(self._entry_with_options({}), registered) == set()

    @pytest.mark.asyncio
    async def test_timer_program_select_is_never_removed(self):
        """The program selector stays even with its schedules off (#880):
        it tells the controller to ignore its own timer."""
        from custom_components.luxtronik2.const import SensorKey as SK

        registered = {
            f"select.luxtronik2_{SK.TIMER_DHW_PROGRAM}",
            f"select.luxtronik2_{SK.TIMER_HEATING_PROGRAM}",
        }
        entry = self._entry_with_options(
            {
                CONF_GROUP_TIMER_SCHEDULE_DHW: False,
                CONF_GROUP_TIMER_SCHEDULE_HEATING: False,
            }
        )
        assert await self._removed(entry, registered) == set()


class TestHomeAssistantVersionGuard:
    """Setup must fail loud on a core older than the integration needs.

    `via_device_id` in the sub-device infos arrived in Home Assistant 2026.8;
    an older core rejects it deep inside `async_get_or_create` with a bare
    TypeError, so the heat pump device sets up and every sub-device entity
    goes unavailable (#799). The schemas are built with probatio, which
    Home Assistant ships from 2026.9. A clear ConfigEntryError before
    connecting is the reachable alternative.
    """

    @pytest.mark.asyncio
    async def test_old_core_raises_config_entry_error_before_connecting(self):
        hass = MagicMock()
        entry = _mock_entry()
        with (
            patch("custom_components.luxtronik2.MAJOR_VERSION", _MIN_MAJOR),
            patch("custom_components.luxtronik2.MINOR_VERSION", _MIN_MINOR - 1),
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                new_callable=AsyncMock,
            ) as connect,
            pytest.raises(ConfigEntryError, match=_REQUIRES_PATTERN),
        ):
            await async_setup_entry(hass, entry)
        connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_old_core_refuses_migration_before_touching_the_entry(self):
        """The entry must keep a version the remedy release can still load."""
        hass = MagicMock()
        entry = _mock_entry(version=1)
        with (
            patch("custom_components.luxtronik2.MAJOR_VERSION", _MIN_MAJOR),
            patch("custom_components.luxtronik2.MINOR_VERSION", _MIN_MINOR - 1),
            pytest.raises(ConfigEntryError, match=_REQUIRES_PATTERN),
        ):
            await async_migrate_entry(hass, entry)
        hass.config_entries.async_update_entry.assert_not_called()

    @pytest.mark.asyncio
    async def test_minimum_core_sets_up(self):
        hass = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.services.has_service.return_value = False
        entry = _mock_entry()
        coordinator = MagicMock()
        coordinator.manufacturer = "Alpha Innotec"
        with (
            patch("custom_components.luxtronik2.MAJOR_VERSION", _MIN_MAJOR),
            patch("custom_components.luxtronik2.MINOR_VERSION", _MIN_MINOR),
            patch(
                "custom_components.luxtronik2.connect_and_get_coordinator",
                new_callable=AsyncMock,
                return_value=coordinator,
            ),
        ):
            assert await async_setup_entry(hass, entry) is True

    @pytest.mark.asyncio
    async def test_error_names_the_last_release_for_each_older_core(self):
        """2026.8 keeps 2026.10.06; 2026.7 and older keep 2026.08.29."""
        with (
            patch("custom_components.luxtronik2.MAJOR_VERSION", 2026),
            patch("custom_components.luxtronik2.MINOR_VERSION", 8),
            pytest.raises(ConfigEntryError) as err,
        ):
            await async_setup_entry(MagicMock(), _mock_entry())
        assert "2026.10.06" in str(err.value)
        assert "2026.08.29" in str(err.value)

    @staticmethod
    def _load_schema_compat(probatio, voluptuous):
        """Execute schema_compat.py on its own with the given library modules."""
        path = (
            Path(__file__).resolve().parents[1]
            / "custom_components"
            / "luxtronik2"
            / "schema_compat.py"
        )
        spec = importlib.util.spec_from_file_location("_schema_compat_probe", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"probatio": probatio, "voluptuous": voluptuous}):
            spec.loader.exec_module(module)
        return module

    def test_schemas_use_probatio_where_it_exists(self):
        probatio, voluptuous = ModuleType("probatio"), ModuleType("voluptuous")
        assert self._load_schema_compat(probatio, voluptuous).vol is probatio

    def test_schemas_still_import_on_a_core_without_probatio(self):
        """Keeps the version guard reachable on Home Assistant 2026.8.

        Without the fallback the module import would fail with a bare
        "No module named 'probatio'" before setup or a flow could explain.
        probatio cannot go in the manifest instead: hassfest rejects listing a
        dependency of Home Assistant itself.
        """
        voluptuous = ModuleType("voluptuous")
        assert self._load_schema_compat(None, voluptuous).vol is voluptuous

    def test_only_schema_compat_imports_voluptuous(self):
        """Home Assistant types its schemas as probatio from 2026.10."""
        package = (
            Path(__file__).resolve().parents[1] / "custom_components" / "luxtronik2"
        )
        offenders = [
            f.name
            for f in package.rglob("*.py")
            if f.name != "schema_compat.py"
            and re.search(r"^\s*(import|from) voluptuous\b", f.read_text("utf-8"), re.M)
        ]
        assert offenders == []

    def test_hacs_json_minimum_matches_guard(self):
        """HACS gates downloads on hacs.json; the guard must agree with it."""
        hacs = json.loads(
            (Path(__file__).resolve().parents[1] / "hacs.json").read_text("utf-8")
        )
        assert hacs["homeassistant"] == f"{_MIN_MAJOR}.{_MIN_MINOR}.0"
