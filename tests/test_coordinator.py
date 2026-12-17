"""Tests for custom_components.luxtronik2.coordinator."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    update_coordinator,
)
from homeassistant.helpers.update_coordinator import UpdateFailed
from packaging.version import Version
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import make_coordinator, make_coordinator_data
from custom_components.luxtronik2 import gating
from custom_components.luxtronik2.const import (
    CONF_SUPPORTS_TIME_24_00,
    CONF_UPDATE_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    DeviceKey,
    LuxCalculation as LC,
    LuxOperationMode,
    LuxParameter as LP,
    LuxRoomThermostatType,
    LuxStatus3Option,
    SensorKey,
)
import custom_components.luxtronik2.coordinator as coord_mod
from custom_components.luxtronik2.coordinator import (
    WRITE_CONFIRM_INITIAL_DELAY,
    WRITE_CONFIRM_MAX_ATTEMPTS,
    WRITE_CONFIRM_MAX_DELAY,
    WRITE_FOLLOWUP_DELAY,
    LuxtronikConnectionError,
    LuxtronikCoordinator,
    LuxtronikSerialNumberError,
    LuxtronikWriteError,
)
from custom_components.luxtronik2.lux_overrides import (
    TimeOfDay,
)
from custom_components.luxtronik2.model import (
    LuxtronikCoordinatorData,
    LuxtronikEntityDescription,
)

# ===========================================================================
# Helpers
# ===========================================================================


def _stub_refresh(coord: LuxtronikCoordinator) -> LuxtronikCoordinator:
    """Replace the refresh calls a write or update test awaits."""
    coord.async_refresh = AsyncMock()
    coord.async_request_refresh = AsyncMock()
    return coord


class TestUpdateIntervalConfig:
    def test_default_update_interval_when_missing(self):
        coord = make_coordinator()
        with patch.object(coord, "_async_update_data", new_callable=AsyncMock):
            pass
        assert coord.update_interval is not None
        assert coord.update_interval == DEFAULT_UPDATE_INTERVAL

    def test_custom_update_interval_from_config(self):
        config = {
            CONF_HOST: "192.168.1.100",
            CONF_PORT: DEFAULT_PORT,
            CONF_UPDATE_INTERVAL: "1 minute (default)",
        }
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=MagicMock(), client=MagicMock(), config=config
            )
        assert coord.update_interval is not None
        assert coord.update_interval.total_seconds() == 60

    def test_unknown_update_interval_falls_back_to_default(self):
        config = {
            CONF_HOST: "192.168.1.100",
            CONF_PORT: DEFAULT_PORT,
            CONF_UPDATE_INTERVAL: "not_a_real_option",
        }
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=MagicMock(), client=MagicMock(), config=config
            )
        assert coord.update_interval is not None
        assert coord.update_interval.total_seconds() == 60

    def test_all_known_intervals_map_correctly(self):
        expected = {
            "10 seconds": 10,
            "30 seconds": 30,
            "1 minute (default)": 60,
            "5 minutes": 300,
        }
        for label, seconds in expected.items():
            config = {
                CONF_HOST: "192.168.1.100",
                CONF_PORT: DEFAULT_PORT,
                CONF_UPDATE_INTERVAL: label,
            }
            with patch("homeassistant.helpers.frame.report_usage"):
                coord = LuxtronikCoordinator(
                    hass=MagicMock(), client=MagicMock(), config=config
                )
            assert coord.update_interval is not None
            assert coord.update_interval.total_seconds() == seconds


# ===========================================================================
# LuxtronikCoordinator properties
# ===========================================================================


class TestCoordinatorProperties:
    def test_unique_id(self):
        coord = make_coordinator(
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
            }
        )
        uid = coord.unique_id
        assert isinstance(uid, str)
        assert "_" in uid  # serial_number_date-serial_number_hex

    def test_model(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": 27})
        assert coord.model == "27"

    def test_model_none(self):
        coord = make_coordinator()
        # No model data → empty string
        assert coord.model == ""

    def test_manufacturer_novelan(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": "BW something"})
        assert coord.manufacturer == "Novelan"

    def test_manufacturer_alpha_innotec(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": "LWP 10"})
        assert coord.manufacturer == "Alpha Innotec"

    def test_manufacturer_buderus_from_firmware(self):
        coord = make_coordinator(
            calculations={"ID_WEB_Code_WP_akt": "LWC407", "ID_WEB_SoftStand": "B1.52"}
        )
        assert coord.manufacturer == "Buderus"

    def test_manufacturer_unknown(self):
        coord = make_coordinator(calculations={"ID_WEB_Code_WP_akt": "UNKNOWN"})
        assert coord.manufacturer is None

    def test_firmware_version(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        assert coord.firmware_version == "V3.90.1"

    def test_firmware_package_version(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        ver = coord.firmware_package_version
        assert isinstance(ver, Version)
        assert ver == Version("3.90.1")

    def test_firmware_package_version_invalid(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "invalid_firmware"})
        ver = coord.firmware_package_version
        assert ver == Version("0")

    def test_firmware_version_minor(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        minor = coord.firmware_version_minor
        assert minor == Version("90.1")

    def test_firmware_version_minor_short(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90"})
        minor = coord.firmware_version_minor
        assert minor == Version("90.0")

    def test_firmware_series(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V3.90.1"})
        assert coord.firmware_series == 3

    def test_firmware_series_of_a_luxtronik_2_0(self):
        """The generation that counts aux heater energy in 0.01 kWh (#752)."""
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "V2.88.3"})
        assert coord.firmware_series == 2

    def test_firmware_series_unparseable(self):
        coord = make_coordinator(calculations={"ID_WEB_SoftStand": "invalid"})
        assert coord.firmware_series == 0

    def test_serial_number(self):
        coord = make_coordinator(
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
            }
        )
        sn = coord.serial_number
        assert "20230101" in sn
        assert "ff" in sn.lower()  # hex(255) = 0xff

    def test_serial_number_missing_date_raises(self):
        coord = make_coordinator()
        with pytest.raises(LuxtronikSerialNumberError):
            _ = coord.serial_number

    def test_room_thermostat_type(self):
        coord = make_coordinator(parameters={"ID_Einst_RFVEinb_akt": 4})
        thermostat_type = coord.room_thermostat_type
        assert thermostat_type == LuxRoomThermostatType.rbe

        coord = make_coordinator(
            parameters={"ID_Einst_RFVEinb_akt": 4}, calculations={"RBE_Version": "4.03"}
        )
        thermostat_type = coord.room_thermostat_type
        assert thermostat_type == LuxRoomThermostatType.rbe_plus

        coord = make_coordinator(parameters={"ID_Einst_RFVEinb_akt": 5})
        thermostat_type = coord.room_thermostat_type
        assert thermostat_type == LuxRoomThermostatType.smart

        coord = make_coordinator(parameters={"ID_Einst_RFVEinb_akt": 99})
        thermostat_type = coord.room_thermostat_type
        assert thermostat_type == 99  # Unknown but returned as int

        coord = make_coordinator(parameters={"ID_Einst_RFVEinb_akt": "unknown"})
        thermostat_type = coord.room_thermostat_type
        assert thermostat_type is None

    def test_room_thermostat_type_missing_param(self):
        coord = make_coordinator()  # No P0033 parameter
        assert coord.room_thermostat_type is None

    def test_room_thermostat_type_get_value_raises(self):
        coord = make_coordinator()
        with patch.object(coord, "get_value", side_effect=Exception("boom")):
            assert coord.room_thermostat_type is None


class TestCoordinatorGetValue:
    def test_get_value_existing(self):
        coord = make_coordinator(calculations={"ID_WEB_Temperatur_TVL": 30.0})
        assert coord.get_value(LC.C0010_FLOW_IN_TEMPERATURE) == 30.0

    def test_get_value_missing(self):
        coord = make_coordinator()
        assert coord.get_value("parameters.nonexistent") is None

    def test_get_sensor_by_id_invalid_format(self):
        coord = make_coordinator()
        assert coord.get_sensor_by_id("no_dot_here") is None

    def test_get_sensor_existing(self):
        coord = make_coordinator(parameters={"ID_Ba_Hz_akt": "Automatic"})
        sensor = coord.get_sensor("parameters", "ID_Ba_Hz_akt")
        assert sensor is not None
        value = sensor[1] if isinstance(sensor, tuple) else sensor.value
        assert value == "Automatic"

    def test_get_sensor_unknown_group(self):
        coord = make_coordinator()
        assert coord.get_sensor("unknown_group", "some_key") is None

    def test_get_sensor_no_data_yet(self):
        coord = make_coordinator()
        coord.data = None
        assert coord.get_sensor("parameters", "some_key") is None


# ===========================================================================
# async operations
# ===========================================================================


class TestCoordinatorAsync:
    @pytest.mark.asyncio
    async def test_async_update_data(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *a, **kw: fn(*a, **kw)
        )

        client = MagicMock()
        from conftest import FakeSensorGroup

        client.parameters = FakeSensorGroup({"key1": "val1"})
        client.calculations = FakeSensorGroup({"key2": "val2"})
        client.visibilities = FakeSensorGroup({"key3": "val3"})

        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=hass,
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )

        data = await coord._async_update_data()
        assert data is not None
        client.read.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_update_data_error(self):
        hass = MagicMock()
        hass.async_add_executor_job = AsyncMock(side_effect=OSError("connection lost"))

        client = MagicMock()
        with patch("homeassistant.helpers.frame.report_usage"):
            coord = LuxtronikCoordinator(
                hass=hass,
                client=client,
                config={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
            )

        with pytest.raises(UpdateFailed):
            await coord._async_update_data()

    @pytest.mark.asyncio
    async def test_async_shutdown(self):
        coord = make_coordinator()
        coord.client = MagicMock()
        # Patch parent shutdown
        with patch.object(
            LuxtronikCoordinator.__bases__[0], "async_shutdown", new_callable=AsyncMock
        ):
            await coord.async_shutdown()
            # client should be deleted
            assert not hasattr(coord, "client") or coord.client is None


# ===========================================================================
# _async_update_data (direct coordinator)
# ===========================================================================


class TestAsyncUpdateDataDirect:
    @pytest.mark.asyncio
    async def test_successful_update(self):
        coord = _stub_refresh(make_coordinator())
        coord.client.parameters = {"p1": 1}
        coord.client.calculations = {"c1": 2}
        coord.client.visibilities = {"v1": 3}
        coord.hass.async_add_executor_job = AsyncMock()
        result = await coord._async_update_data()
        assert result.parameters == {"p1": 1}

    @pytest.mark.asyncio
    async def test_update_raises_update_failed(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=Exception("read fail")
        )
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()

    @pytest.mark.asyncio
    async def test_unreachable_controller_raises_update_failed_unreachable(self):
        # A network failure is the controller being unreachable: HA 2026.12
        # logs UpdateFailedUnreachable at info level instead of error.
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=ConnectionRefusedError("refused")
        )
        with (
            patch.object(coord_mod, "UpdateFailedUnreachable", _Unreachable),
            pytest.raises(_Unreachable) as exc_info,
        ):
            await coord._async_update_data()
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "heat_pump_unreachable"
        assert exc_info.value.translation_placeholders == {"error": "refused"}

    @pytest.mark.asyncio
    async def test_other_read_error_stays_update_failed(self):
        # Anything that is not a network failure (a malformed reply, a bug)
        # keeps the error-level UpdateFailed.
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock(side_effect=ValueError("bad"))
        with (
            patch.object(coord_mod, "UpdateFailedUnreachable", _Unreachable),
            pytest.raises(UpdateFailed) as exc_info,
        ):
            await coord._async_update_data()
        assert not isinstance(exc_info.value, _Unreachable)
        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "update_failed"
        assert exc_info.value.translation_placeholders == {"error": "bad"}

    def test_update_failed_unreachable_falls_back_before_ha_2026_12(self):
        # HA 2026.12 added the class; older releases get plain UpdateFailed.
        expected = getattr(update_coordinator, "UpdateFailedUnreachable", UpdateFailed)
        assert coord_mod.UpdateFailedUnreachable is expected


class _Unreachable(UpdateFailed):
    """Stand-in for HA 2026.12's UpdateFailedUnreachable on older cores."""


# ===========================================================================
# async_write
# ===========================================================================


class TestAsyncWrite:
    @pytest.mark.asyncio
    async def test_successful_write(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        # Make async_refresh update data
        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"test_param": (0, 42)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh
        result = await coord.async_write("test_param", 42)
        assert result is not None

    @pytest.mark.asyncio
    async def test_write_error(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=Exception("write fail")
        )
        with pytest.raises(LuxtronikWriteError):
            await coord.async_write("param", 1)

    @pytest.mark.asyncio
    async def test_write_mismatch_raises(self):
        """If the device rejects/clamps a write, the read-back after refresh
        will differ from what was written - this must surface as an error,
        not just a debug log, so the UI re-syncs instead of showing a stale
        optimistic value."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            # Device clamped the write: asked for 42, device kept 40.
            coord.data = LuxtronikCoordinatorData(
                parameters={"test_param": (0, 40)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        with pytest.raises(HomeAssistantError) as exc_info:
            await coord.async_write("test_param", 42)
        assert not isinstance(exc_info.value, LuxtronikWriteError)
        assert exc_info.value.translation_key == "write_confirmation_mismatch"

    @pytest.mark.asyncio
    async def test_write_match_with_float_rounding_does_not_raise(self):
        """Confirmation must tolerate float noise from 0.1-step datatypes
        (e.g. Celsius: raw/10) instead of raising on a spurious mismatch."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"test_param": (0, 21.500000000000004)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        result = await coord.async_write("test_param", 21.5)
        assert result is not None


class TestAsyncWriteMany:
    @pytest.mark.asyncio
    async def test_batch_does_not_inherit_entries_left_by_an_earlier_failure(self):
        """A batch owns the queue: whatever an earlier failed write left
        behind must not ride along on this one.

        `_write`'s own `finally` cannot cover every case - a `connect()`
        failure (the common one when the controller is rebooting) raises
        before `_write` is ever entered, so the previous batch's entries are
        still queued when this one starts.
        """
        coord = _stub_refresh(make_coordinator())
        # A plain mock client: the fake sensor group ignores a set queue.
        coord.client = MagicMock()

        queue: dict[Any, Any] = {"stale_param": 500}
        coord.client.parameters.queue = queue
        coord.client.parameters.set = lambda target, value: queue.__setitem__(
            target, value
        )
        written_batches: list[dict[Any, Any]] = []
        coord.client.write = lambda: written_batches.append(dict(queue))

        async def run(fn, *args):
            return fn(*args)

        coord.hass.async_add_executor_job = AsyncMock(side_effect=run)

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, "06:00")},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        await coord.async_write_many([("p1", "06:00")])

        assert written_batches == [{"p1": "06:00"}]

    @pytest.mark.asyncio
    async def test_concurrent_batches_do_not_clear_each_other(self):
        """An automation touching several entities fires several overlapping
        writes. Clearing the queue at the start of a batch must never discard
        a *different* batch's pending parameters - the clear, the queueing and
        the flush are one critical section under `self._lock`.
        """
        coord = _stub_refresh(make_coordinator())
        # A plain mock client: the fake sensor group ignores a set queue.
        coord.client = MagicMock()

        queue: dict[Any, Any] = {}
        coord.client.parameters.queue = queue
        coord.client.parameters.set = lambda target, value: queue.__setitem__(
            target, value
        )
        written_batches: list[dict[Any, Any]] = []
        coord.client.write = lambda: written_batches.append(dict(queue))

        async def run(fn, *args):
            # Yield control so the two batches genuinely interleave; without
            # the lock this is where one would clear the other's queue.
            await asyncio.sleep(0)
            return fn(*args)

        coord.hass.async_add_executor_job = AsyncMock(side_effect=run)

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, "06:00"), "p2": (0, "22:00")},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        await asyncio.gather(
            coord.async_write_many([("p1", "06:00")]),
            coord.async_write_many([("p2", "22:00")]),
        )

        # Each batch flushed exactly its own parameter, and neither was lost.
        assert sorted(written_batches, key=lambda batch: sorted(batch)) == [
            {"p1": "06:00"},
            {"p2": "22:00"},
        ]

    @pytest.mark.asyncio
    async def test_queues_all_pairs_before_single_write_call(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, "06:00"), "p2": (0, "22:00")},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        await coord.async_write_many([("p1", "06:00"), ("p2", "22:00")])

        calls = coord.hass.async_add_executor_job.await_args_list
        # Two parameters.set calls followed by exactly one client.write call.
        assert calls[0].args[0] == coord.client.parameters.set
        assert calls[0].args[1:] == ("p1", "06:00")
        assert calls[1].args[0] == coord.client.parameters.set
        assert calls[1].args[1:] == ("p2", "22:00")
        assert calls[2].args == (coord.client.write,)
        assert len(calls) == 3

    @pytest.mark.asyncio
    async def test_issues_single_refresh(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()
        coord.async_refresh = AsyncMock(
            side_effect=lambda: setattr(
                coord,
                "data",
                LuxtronikCoordinatorData(
                    parameters={"p1": (0, "06:00"), "p2": (0, "22:00")},
                    calculations={},
                    visibilities={},
                ),
            )
        )

        await coord.async_write_many([("p1", "06:00"), ("p2", "22:00")])

        coord.async_refresh.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_single_pair_matches_async_write_behavior(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"test_param": (0, 42)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh
        result = await coord.async_write_many([("test_param", 42)])
        assert result is not None

    @pytest.mark.asyncio
    async def test_mismatch_reports_offending_parameter(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, "06:00"), "p2": (0, "00:00")},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        with pytest.raises(HomeAssistantError) as exc_info:
            await coord.async_write_many([("p1", "06:00"), ("p2", "22:00")])
        assert exc_info.value.translation_key == "write_confirmation_mismatch"
        details = exc_info.value.translation_placeholders["details"]
        assert "p2" in details
        assert "p1" not in details

    @pytest.mark.asyncio
    async def test_refresh_failure_raises_distinct_error_not_mismatch(self):
        """DataUpdateCoordinator.async_refresh() swallows failures internally
        (logs, does not raise) rather than propagating them. If the post-write
        refresh fails, self.data stays at its stale pre-write value, and
        comparing the newly-written value against stale data would almost
        always look like a mismatch - misleadingly claiming the device
        rejected the write when only the confirming read failed. This must
        surface as a distinct error, not write_confirmation_mismatch, and the
        mismatch comparison must not run against stale data at all."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            # async_refresh() "succeeds" (returns normally, no exception) but
            # leaves last_update_success False and self.data untouched/stale,
            # exactly like a real transient socket hiccup during the read.
            coord.last_update_success = False

        coord.async_refresh = fake_refresh

        with pytest.raises(HomeAssistantError) as exc_info:
            await coord.async_write_many([("p1", "06:00")])

        assert exc_info.value.translation_key == "write_confirmation_unavailable"
        assert exc_info.value.translation_key != "write_confirmation_mismatch"

    @pytest.mark.asyncio
    async def test_refresh_success_with_flag_true_still_confirms_normally(self):
        """Sanity check: when last_update_success is True (the normal case)
        and the written value matches, async_write_many must still return
        normally - no regression from the new check."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            coord.last_update_success = True
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, "06:00")},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        result = await coord.async_write_many([("p1", "06:00")])
        assert result is not None


class TestWriteConfirmRetry:
    """Some controllers (e.g. LWC407 / firmware V1.88.3, issue #729) do not
    reflect a freshly written parameter in their readable register block for
    a few hundred ms, so the first confirming read still returns the old
    value. The write itself succeeded, so confirmation must be retried before
    the mismatch is reported as a failure."""

    @pytest.mark.asyncio
    async def test_stale_first_readback_confirms_on_retry(self):
        """A controller that needs a moment to apply the write must not be
        reported as having rejected it."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()
        refreshes = 0

        async def fake_refresh():
            nonlocal refreshes
            refreshes += 1
            # First read-back is still the pre-write value; second has applied.
            value = "Holidays" if refreshes == 1 else "Automatic"
            coord.data = LuxtronikCoordinatorData(
                parameters={"ID_Einst_BA_Lueftung_akt": (0, value)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        with patch(
            "custom_components.luxtronik2.coordinator.asyncio.sleep", new=AsyncMock()
        ):
            result = await coord.async_write("ID_Einst_BA_Lueftung_akt", "Automatic")

        assert result is not None
        assert refreshes == 2

    @pytest.mark.asyncio
    async def test_retry_delay_is_awaited_not_blocking(self):
        """The retry wait must yield to the event loop (await asyncio.sleep),
        never block it - this runs inside Home Assistant's loop."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()
        refreshes = 0

        async def fake_refresh():
            nonlocal refreshes
            refreshes += 1
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, 40 if refreshes == 1 else 42)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh
        sleep_mock = AsyncMock()

        with patch(
            "custom_components.luxtronik2.coordinator.asyncio.sleep", new=sleep_mock
        ):
            await coord.async_write("p1", 42)

        sleep_mock.assert_awaited_once_with(WRITE_CONFIRM_INITIAL_DELAY)

    @pytest.mark.asyncio
    async def test_immediate_confirmation_never_sleeps(self):
        """Controllers that apply the write instantly (~3ms measured) must pay
        no delay penalty: exactly one refresh, no wait."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()
        refreshes = 0

        async def fake_refresh():
            nonlocal refreshes
            refreshes += 1
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, 42)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh
        sleep_mock = AsyncMock()

        with patch(
            "custom_components.luxtronik2.coordinator.asyncio.sleep", new=sleep_mock
        ):
            await coord.async_write("p1", 42)

        assert refreshes == 1
        sleep_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_retry_delays_back_off_and_stay_capped(self):
        """Each retry is a full read (~1900 values), so repeated probing is
        expensive: the delay doubles to stop hammering a value that is not
        converging, but stays capped so the final wait cannot overshoot the
        retry budget."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            # Never converges, so every retry is used.
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, 40)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh
        sleep_mock = AsyncMock()

        with (
            patch(
                "custom_components.luxtronik2.coordinator.asyncio.sleep",
                new=sleep_mock,
            ),
            pytest.raises(HomeAssistantError),
        ):
            await coord.async_write("p1", 42)

        delays = [call.args[0] for call in sleep_mock.await_args_list]
        assert delays == [0.1, 0.2, 0.4, 0.8, 1.0]
        assert max(delays) == WRITE_CONFIRM_MAX_DELAY
        assert delays[0] == WRITE_CONFIRM_INITIAL_DELAY

    @pytest.mark.asyncio
    async def test_genuinely_rejected_write_still_raises_after_retries(self):
        """A clamped/rejected write never converges, so it must still surface
        as write_confirmation_mismatch once the retry budget is spent."""
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()
        refreshes = 0

        async def fake_refresh():
            nonlocal refreshes
            refreshes += 1
            # Device clamped the write and will never report 42.
            coord.data = LuxtronikCoordinatorData(
                parameters={"p1": (0, 40)},
                calculations={},
                visibilities={},
            )

        coord.async_refresh = fake_refresh

        with (
            patch(
                "custom_components.luxtronik2.coordinator.asyncio.sleep",
                new=AsyncMock(),
            ),
            pytest.raises(HomeAssistantError) as exc_info,
        ):
            await coord.async_write("p1", 42)

        assert exc_info.value.translation_key == "write_confirmation_mismatch"
        assert refreshes == WRITE_CONFIRM_MAX_ATTEMPTS


class TestWriteFollowUpRefresh:
    """A confirmed write arms one delayed follow-up read.

    The controller applies the written value immediately, but any behaviour
    the value triggers (a DHW run starting after a setpoint change, say) takes
    the controller a few seconds to compute. Without a follow-up read, Home
    Assistant shows that reaction only on the next regular poll.
    """

    @staticmethod
    def _confirming_coordinator(parameter: str, value: Any):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock()

        async def fake_refresh():
            coord.data = LuxtronikCoordinatorData(
                parameters={parameter: (0, value)}, calculations={}, visibilities={}
            )

        coord.async_refresh = fake_refresh
        coord.async_request_refresh = AsyncMock()
        return coord

    @pytest.mark.asyncio
    async def test_confirmed_write_schedules_follow_up_refresh(self):
        coord = self._confirming_coordinator("p1", 42)
        with patch(
            "custom_components.luxtronik2.coordinator.async_call_later"
        ) as call_later:
            await coord.async_write("p1", 42)

        call_later.assert_called_once()
        hass, delay, action = call_later.call_args.args
        assert hass is coord.hass
        assert delay == WRITE_FOLLOWUP_DELAY

        coord.async_request_refresh.assert_not_called()
        await action(None)
        coord.async_request_refresh.assert_awaited_once()
        assert coord._write_followup_unsub is None

    @pytest.mark.asyncio
    async def test_burst_of_writes_keeps_only_last_follow_up(self):
        coord = self._confirming_coordinator("p1", 42)
        first_unsub = MagicMock()
        second_unsub = MagicMock()
        with patch(
            "custom_components.luxtronik2.coordinator.async_call_later",
            side_effect=[first_unsub, second_unsub],
        ):
            await coord.async_write("p1", 42)
            await coord.async_write("p1", 42)

        first_unsub.assert_called_once()
        second_unsub.assert_not_called()

    @pytest.mark.asyncio
    async def test_failed_write_schedules_no_follow_up(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=Exception("write fail")
        )
        with (
            patch(
                "custom_components.luxtronik2.coordinator.async_call_later"
            ) as call_later,
            pytest.raises(LuxtronikWriteError),
        ):
            await coord.async_write("p1", 1)

        call_later.assert_not_called()

    @pytest.mark.asyncio
    async def test_new_write_cancels_stale_follow_up_before_writing(self):
        """The pending timer goes before the next write starts, not after it
        confirms - so a follow-up armed by write A cannot fire in the middle
        of write B's (possibly seconds-long) confirmation loop."""
        coord = self._confirming_coordinator("p1", 42)
        stale_unsub = MagicMock()
        with patch(
            "custom_components.luxtronik2.coordinator.async_call_later",
            return_value=stale_unsub,
        ):
            await coord.async_write("p1", 42)

        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=Exception("write fail")
        )
        with (
            patch("custom_components.luxtronik2.coordinator.async_call_later"),
            pytest.raises(LuxtronikWriteError),
        ):
            await coord.async_write("p1", 43)

        stale_unsub.assert_called_once()
        assert coord._write_followup_unsub is None

    @pytest.mark.asyncio
    async def test_shutdown_cancels_pending_follow_up(self):
        coord = self._confirming_coordinator("p1", 42)
        unsub = MagicMock()
        with patch(
            "custom_components.luxtronik2.coordinator.async_call_later",
            return_value=unsub,
        ):
            await coord.async_write("p1", 42)

        with patch.object(
            LuxtronikCoordinator.__bases__[0], "async_shutdown", new_callable=AsyncMock
        ):
            await coord.async_shutdown()

        unsub.assert_called_once()


class TestWriteConfirmed:
    """Unit tests for the read-back comparison helper used by async_write /
    async_write_many."""

    def test_exact_match(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed("06:00", "06:00") is True

    def test_exact_mismatch(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed("06:00", "07:00") is False

    def test_int_vs_float_numeric_match(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed(42, 42.0) is True

    def test_rounds_to_one_decimal_for_float_noise(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed(21.5, 21.500000000000004) is True

    def test_numeric_mismatch_beyond_tolerance(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed(21.5, 21.7) is False

    def test_bool_and_int_equivalence(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed(True, 1) is True
        assert _write_confirmed(False, 0) is True

    def test_type_mismatch_no_coercion(self):
        from custom_components.luxtronik2.coordinator import _write_confirmed

        assert _write_confirmed("42", 42) is False


# ===========================================================================
# async_shutdown (direct coordinator)
# ===========================================================================


class TestAsyncShutdownDirect:
    @pytest.mark.asyncio
    async def test_shutdown_with_client(self):
        coord = _stub_refresh(make_coordinator())
        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda fn, *a, **kw: fn(*a, **kw)
        )
        client = coord.client
        with patch(
            "homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_shutdown",
            new_callable=AsyncMock,
        ):
            await coord.async_shutdown()
        assert not hasattr(coord, "client")
        client.disconnect.assert_called_once()

    @pytest.mark.asyncio
    async def test_shutdown_without_client(self):
        coord = _stub_refresh(make_coordinator())
        del coord.client
        with patch(
            "homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_shutdown",
            new_callable=AsyncMock,
        ):
            await coord.async_shutdown()


# ===========================================================================
# Gating delegates, get_device
# ===========================================================================


class TestGatingDelegates:
    """The coordinator forwards the gating names its callers use."""

    @staticmethod
    def _recorder(monkeypatch, name: str):
        calls = []
        result = object()

        def record(*args):
            calls.append(args)
            return result

        monkeypatch.setattr(gating, name, record)
        return calls, result

    def test_device_key_active(self, monkeypatch):
        coord = make_coordinator()
        calls, result = self._recorder(monkeypatch, "device_key_active")
        assert coord.device_key_active(DeviceKey.cooling) is result
        assert calls == [(coord, DeviceKey.cooling)]

    @pytest.mark.parametrize("name", ["entity_active", "entity_supported"])
    def test_description_check(self, monkeypatch, name):
        coord = make_coordinator()
        calls, result = self._recorder(monkeypatch, name)
        desc = LuxtronikEntityDescription(key="test")
        assert getattr(coord, name)(desc) is result
        assert calls == [(coord, desc)]

    def test_gate_condition_fails(self, monkeypatch):
        coord = make_coordinator()
        calls, result = self._recorder(monkeypatch, "gate_condition_fails")
        assert coord.gate_condition_fails(LP.P1010_IS_TWIN, "!= 0") is result
        assert calls == [(coord, LP.P1010_IS_TWIN, "!= 0")]

    @pytest.mark.parametrize("name", ["has_domestic_water", "solar_ruled_out"])
    def test_property(self, monkeypatch, name):
        coord = make_coordinator()
        calls, result = self._recorder(monkeypatch, name)
        assert getattr(coord, name) is result
        assert calls == [(coord,)]


class TestGetDevice:
    def test_get_device_creates_info(self):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
            },
        )
        device = coord.get_device(DeviceKey.heatpump)
        assert device is not None


# ===========================================================================
# LuxtronikConnectionError
# ===========================================================================


class TestLuxtronikConnectionError:
    def test_message_format(self):
        orig = ConnectionRefusedError("refused")
        err = LuxtronikConnectionError("192.168.1.100", DEFAULT_PORT, orig)
        assert "192.168.1.100" in str(err)
        assert str(DEFAULT_PORT) in str(err)
        assert "ConnectionRefusedError" in str(err)
        assert err.host == "192.168.1.100"
        assert err.port == DEFAULT_PORT
        assert err.original is orig


# ===========================================================================
# connect_and_get_coordinator
# ===========================================================================


class TestConnectAndGetCoordinator:
    @pytest.fixture(autouse=True)
    def _reset_overrides_flag(self):
        """Reset the global _OVERRIDES_APPLIED flag before each test."""
        import custom_components.luxtronik2.coordinator as coord_mod

        coord_mod._OVERRIDES_APPLIED = False
        yield
        coord_mod._OVERRIDES_APPLIED = False

    @pytest.mark.asyncio
    async def test_connect_failure_raises_connection_error(self):
        from custom_components.luxtronik2.coordinator import connect_and_get_coordinator

        config = {CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT}

        with patch(
            "custom_components.luxtronik2.coordinator.LuxtronikCoordinator.connect",
            side_effect=ConnectionRefusedError("refused"),
        ):
            with pytest.raises(LuxtronikConnectionError) as exc_info:
                await connect_and_get_coordinator(MagicMock(), config)
            assert exc_info.value.host == "192.168.1.100"
            assert exc_info.value.port == DEFAULT_PORT

    @pytest.mark.asyncio
    async def test_overrides_applied_once(self):
        from custom_components.luxtronik2.coordinator import connect_and_get_coordinator

        config = {CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT}

        with (
            patch(
                "custom_components.luxtronik2.coordinator.LuxtronikCoordinator.connect",
                side_effect=ConnectionRefusedError("refused"),
            ),
            patch(
                "custom_components.luxtronik2.coordinator.update_Luxtronik_HeatpumpCodes"
            ) as mock_hpc,
            patch(
                "custom_components.luxtronik2.coordinator.update_Luxtronik_Parameters"
            ) as mock_params,
            patch(
                "custom_components.luxtronik2.coordinator.isolate_instance_data"
            ) as mock_iso,
        ):
            # First call applies overrides
            with pytest.raises(LuxtronikConnectionError):
                await connect_and_get_coordinator(MagicMock(), config)
            assert mock_hpc.call_count == 1
            assert mock_params.call_count == 1
            assert mock_iso.call_count == 1

    @pytest.mark.asyncio
    async def test_initial_refresh_uses_async_refresh_for_dict_config(self):
        from custom_components.luxtronik2.coordinator import connect_and_get_coordinator

        config = {CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT}
        coordinator = MagicMock()
        coordinator.async_refresh = AsyncMock()
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with patch(
            "custom_components.luxtronik2.coordinator.LuxtronikCoordinator.connect",
            new_callable=AsyncMock,
            return_value=coordinator,
        ):
            result = await connect_and_get_coordinator(MagicMock(), config)

        assert result is coordinator
        coordinator.async_refresh.assert_awaited_once()
        coordinator.async_config_entry_first_refresh.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_initial_refresh_failure_raises_connection_error(self):
        """async_refresh() swallows failures; connect_and_get_coordinator must not."""
        from custom_components.luxtronik2.coordinator import connect_and_get_coordinator

        config = {CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT}
        coordinator = MagicMock()
        coordinator.async_refresh = AsyncMock()
        coordinator.last_update_success = False

        with (
            patch(
                "custom_components.luxtronik2.coordinator.LuxtronikCoordinator.connect",
                new_callable=AsyncMock,
                return_value=coordinator,
            ),
            pytest.raises(LuxtronikConnectionError),
        ):
            await connect_and_get_coordinator(MagicMock(), config)

    @pytest.mark.asyncio
    async def test_initial_refresh_uses_config_entry_first_refresh_for_config_entry(
        self,
    ):
        from custom_components.luxtronik2.coordinator import connect_and_get_coordinator

        config_entry = MagicMock(spec=ConfigEntry)
        config_entry.data = {CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT}
        config_entry.options = {}
        coordinator = MagicMock()
        coordinator.async_refresh = AsyncMock()
        coordinator.async_config_entry_first_refresh = AsyncMock()

        with patch(
            "custom_components.luxtronik2.coordinator.LuxtronikCoordinator.connect",
            new_callable=AsyncMock,
            return_value=coordinator,
        ):
            result = await connect_and_get_coordinator(MagicMock(), config_entry)

        assert result is coordinator
        coordinator.async_config_entry_first_refresh.assert_awaited_once()
        coordinator.async_refresh.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_config_entry_options_merged(self):
        from custom_components.luxtronik2.coordinator import connect_and_get_coordinator

        config_entry = MagicMock(spec=ConfigEntry)
        config_entry.data = {CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT}
        config_entry.options = {"update_interval": "5 minutes"}

        with (
            patch(
                "custom_components.luxtronik2.coordinator.LuxtronikCoordinator.connect",
                side_effect=ConnectionRefusedError("refused"),
            ),
            pytest.raises(LuxtronikConnectionError),
        ):
            await connect_and_get_coordinator(MagicMock(), config_entry)


# ===========================================================================
# DHW transition hold (issue #519)
# ===========================================================================


class TestDhwTransitionHold:
    """Cross-poll lifecycle of the DHW transition hold (issue #519)."""

    def _coord(self) -> LuxtronikCoordinator:
        return make_coordinator()

    def _data(self, status: str, recirculation: bool) -> LuxtronikCoordinatorData:
        return make_coordinator_data(
            calculations={
                "ID_WEB_WP_BZ_akt": status,
                "ID_WEB_HauptMenuStatus_Zeile3": LuxStatus3Option.no_request,
                "ID_WEB_BUPout": recirculation,
                "ID_WEB_ZW1out": False,
            }
        )

    def test_dhw_poll_arms_the_hold_but_does_not_flag_it(self):
        """While DHW is genuinely reported there is nothing to hold."""
        coord = self._coord()
        data = self._data(LuxOperationMode.domestic_water, recirculation=True)
        coord._update_dhw_transition_hold(data)
        assert data.dhw_transition_hold is False
        assert coord._dhw_hold_until is not None

    def test_next_poll_holds_when_pump_still_running(self, freezer):
        """The transition poll right after DHW must be flagged as held."""
        coord = self._coord()
        freezer.move_to("2026-08-08 12:00:00+00:00")
        coord._update_dhw_transition_hold(
            self._data(LuxOperationMode.domestic_water, recirculation=True)
        )
        freezer.move_to("2026-08-08 12:01:00+00:00")
        data = self._data(LuxOperationMode.no_request, recirculation=True)
        coord._update_dhw_transition_hold(data)
        assert data.dhw_transition_hold is True

    def test_no_hold_when_pump_stopped(self, freezer):
        """Pump off means the DHW cycle really ended - report no_request."""
        coord = self._coord()
        freezer.move_to("2026-08-08 12:00:00+00:00")
        coord._update_dhw_transition_hold(
            self._data(LuxOperationMode.domestic_water, recirculation=True)
        )
        freezer.move_to("2026-08-08 12:01:00+00:00")
        data = self._data(LuxOperationMode.no_request, recirculation=False)
        coord._update_dhw_transition_hold(data)
        assert data.dhw_transition_hold is False
        assert coord._dhw_hold_until is None

    def test_hold_expires_after_the_configured_window(self, freezer):
        """A permanently running recirculation pump must not latch DHW forever."""
        coord = self._coord()
        freezer.move_to("2026-08-08 12:00:00+00:00")
        coord._update_dhw_transition_hold(
            self._data(LuxOperationMode.domestic_water, recirculation=True)
        )
        freezer.move_to("2026-08-08 12:06:00+00:00")  # > DHW_TRANSITION_HOLD
        data = self._data(LuxOperationMode.no_request, recirculation=True)
        coord._update_dhw_transition_hold(data)
        assert data.dhw_transition_hold is False
        assert coord._dhw_hold_until is None

    def test_hold_does_not_start_from_pump_alone(self):
        """Without a preceding genuine DHW state the pump alone proves nothing."""
        coord = self._coord()
        data = self._data(LuxOperationMode.no_request, recirculation=True)
        coord._update_dhw_transition_hold(data)
        assert data.dhw_transition_hold is False

    def test_hold_does_not_extend_itself(self, freezer):
        """The deadline is anchored to the last genuine DHW poll, not refreshed."""
        coord = self._coord()
        freezer.move_to("2026-08-08 12:00:00+00:00")
        coord._update_dhw_transition_hold(
            self._data(LuxOperationMode.domestic_water, recirculation=True)
        )
        deadline = coord._dhw_hold_until
        freezer.move_to("2026-08-08 12:02:00+00:00")
        coord._update_dhw_transition_hold(
            self._data(LuxOperationMode.no_request, recirculation=True)
        )
        assert coord._dhw_hold_until == deadline


class TestDetectTime2400Support:
    """Latching whether the controller stores "24:00" as a schedule end time.

    See `_detect_time_24_00_support` and issue #787: most controllers cap at
    "23:59", a few accept "24:00" and store 86400. Only the controller can
    put that value in a register, so observing it is the proof.
    """

    @staticmethod
    def _data(**times: str) -> LuxtronikCoordinatorData:
        """Coordinator data whose schedule registers are real TimeOfDay sensors."""
        data = make_coordinator_data()
        sensors = {}
        for name, value in times.items():
            sensor = TimeOfDay(name)
            sensor.value = value
            sensors[name] = sensor
        data.parameters._data = sensors
        return data

    @staticmethod
    def _coordinator(hass, entry_data: dict[str, Any] | None = None):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_HOST: "192.168.1.100",
                CONF_PORT: DEFAULT_PORT,
                **(entry_data or {}),
            },
        )
        entry.add_to_hass(hass)
        coord = make_coordinator(hass=hass)
        coord.config_entry = entry
        return coord, entry

    async def test_latches_when_a_schedule_register_holds_24_00(
        self, hass: HomeAssistant
    ) -> None:
        coord, entry = self._coordinator(hass)

        coord._detect_time_24_00_support(
            self._data(ID_Einst_BwWO_zeit_0_0="14:00", ID_Einst_BwWO_zeit_0_1="24:00")
        )
        await hass.async_block_till_done()

        assert entry.data[CONF_SUPPORTS_TIME_24_00] is True

    async def test_does_not_latch_without_a_24_00_anywhere(
        self, hass: HomeAssistant
    ) -> None:
        coord, entry = self._coordinator(hass)

        coord._detect_time_24_00_support(
            self._data(ID_Einst_BwWO_zeit_0_0="14:00", ID_Einst_BwWO_zeit_0_1="23:59")
        )
        await hass.async_block_till_done()

        assert CONF_SUPPORTS_TIME_24_00 not in entry.data

    async def test_ignores_a_non_schedule_sensor_holding_the_string(
        self, hass: HomeAssistant
    ) -> None:
        """Only TimeOfDay registers count - a stray string is not evidence."""
        coord, entry = self._coordinator(hass)
        data = make_coordinator_data(parameters={"ID_Something_Else": "24:00"})

        coord._detect_time_24_00_support(data)
        await hass.async_block_till_done()

        assert CONF_SUPPORTS_TIME_24_00 not in entry.data

    async def test_does_not_update_the_entry_again_once_latched(
        self, hass: HomeAssistant
    ) -> None:
        """The entry update reloads the entry, so it must happen exactly once."""
        coord, _entry = self._coordinator(hass, {CONF_SUPPORTS_TIME_24_00: True})

        with patch.object(hass.config_entries, "async_update_entry") as update_entry:
            coord._detect_time_24_00_support(self._data(ID_Einst_BwWO_zeit_0_1="24:00"))

        update_entry.assert_not_called()

    async def test_latches_from_a_poll(self, hass: HomeAssistant) -> None:
        """The detection has to be wired into `_async_update_data` itself."""
        coord, entry = self._coordinator(hass)
        data = self._data(
            ID_Einst_BwWO_zeit_0_0="14:00", ID_Einst_BwWO_zeit_0_1="24:00"
        )
        coord.client.parameters = data.parameters
        coord.client.calculations = data.calculations
        coord.client.visibilities = data.visibilities

        await coord._async_update_data()
        await hass.async_block_till_done()

        assert entry.data[CONF_SUPPORTS_TIME_24_00] is True

    async def test_is_a_no_op_without_a_config_entry(self) -> None:
        """Diagnostics and tests build coordinators with no entry attached."""
        coord = make_coordinator()
        coord.config_entry = None

        coord._detect_time_24_00_support(self._data(ID_Einst_BwWO_zeit_0_1="24:00"))


# ===========================================================================
# Manual EVU2 input (#500)
# ===========================================================================


class TestEvu2Manual:
    """The user-supplied SG2 state on units where no register reports it."""

    def _coord(self, model: str = "MSW2-9S") -> LuxtronikCoordinator:
        coord = make_coordinator(
            parameters={"ID_Einst_SmartGrid": "plus_minus"},
            calculations={"ID_WEB_Code_WP_akt": model},
        )
        coord.async_update_listeners = MagicMock()
        return coord

    def _poll(
        self,
        coord: LuxtronikCoordinator,
        model: str = "MSW2-9S",
        smart_grid: str = "plus_minus",
    ):
        data = make_coordinator_data(
            parameters={"ID_Einst_SmartGrid": smart_grid},
            calculations={"ID_WEB_Code_WP_akt": model},
        )
        coord._apply_evu2_manual(data)
        return data

    def test_is_none_with_smart_grid_off(self):
        """The switch does not exist then, so its value must not steer anything."""
        coord = self._coord()
        coord.set_evu2_manual(True)
        assert self._poll(coord, smart_grid="off").evu2_manual is None

    def test_setting_is_readable_whether_applied_or_not(self):
        """The switch shows this, so it must not vanish while SG is off."""
        coord = self._coord()
        coord.set_evu2_manual(True)
        self._poll(coord, smart_grid="off")
        assert coord.evu2_manual is True

    def test_value_survives_smart_grid_off_and_on(self):
        """Turning SG off and on again within a session keeps the setting."""
        coord = self._coord()
        coord.set_evu2_manual(True)
        self._poll(coord, smart_grid="off")
        assert self._poll(coord).evu2_manual is True

    def test_defaults_to_off_on_a_listed_model(self):
        """Off is what calc 185 reads there today, so nothing moves on upgrade."""
        coord = self._coord()
        assert self._poll(coord).evu2_manual is False

    def test_is_none_on_other_models(self):
        """None tells the resolver to keep reading calc 185."""
        coord = self._coord("MSW4-16")
        coord.set_evu2_manual(True)
        assert self._poll(coord, "MSW4-16").evu2_manual is None

    def test_value_carries_into_every_later_poll(self):
        """Each poll builds fresh data, so the value must live on the coordinator."""
        coord = self._coord()
        coord.set_evu2_manual(True)
        assert self._poll(coord).evu2_manual is True
        assert self._poll(coord).evu2_manual is True

    def test_set_applies_to_current_data_and_notifies(self):
        """The status sensor must follow a toggle now, not at the next poll."""
        coord = self._coord()
        coord._apply_evu2_manual(coord.data)

        coord.set_evu2_manual(True)

        assert coord.data.evu2_manual is True
        coord.async_update_listeners.assert_called_once()

    def test_set_on_other_models_leaves_data_alone(self):
        coord = self._coord("MSW4-16")
        coord.set_evu2_manual(True)
        assert coord.data.evu2_manual is None

    @pytest.mark.asyncio
    async def test_wired_into_async_update_data(self):
        coord = self._coord()
        coord.set_evu2_manual(True)

        data = await coord._async_update_data()

        assert data.evu2_manual is True


class TestEvu2ManualRestore:
    """The manual SG2 value is loaded before any platform computes a state.

    Restoring it in the switch is too late: platforms set up concurrently, so
    the SmartGrid status sensor could publish a state computed from the default
    and flip once the switch arrived - a spurious change on every restart.

    Every test seeds the data the way setup does - the first refresh has run,
    and applied the default, before the restore - and asserts on the data the
    entities read, not on the coordinator's private copy.
    """

    def _coord(self, hass: HomeAssistant, model: str = "MSW2-9S"):
        from custom_components.luxtronik2.const import CONF_HA_SENSOR_PREFIX

        coord = make_coordinator(
            hass=hass,
            parameters={"ID_Einst_SmartGrid": "plus_minus"},
            calculations={"ID_WEB_Code_WP_akt": model},
        )
        coord._config = {**coord._config, CONF_HA_SENSOR_PREFIX: DOMAIN}
        coord._apply_evu2_manual(coord.data)
        return coord

    def _register(
        self, hass: HomeAssistant, state: str, object_id: str, disabled_by=None
    ):
        from homeassistant.core import State
        from homeassistant.helpers import entity_registry as er
        from pytest_homeassistant_custom_component.common import mock_restore_cache

        entity = er.async_get(hass).async_get_or_create(
            "switch",
            DOMAIN,
            f"switch.{DOMAIN}_{SensorKey.EVU2_MANUAL}",
            suggested_object_id=object_id,
            disabled_by=disabled_by,
        )
        mock_restore_cache(hass, [State(entity.entity_id, state)])

    @pytest.mark.parametrize(("state", "expected"), [("on", True), ("off", False)])
    async def test_restores_last_state(
        self, hass: HomeAssistant, state: str, expected: bool
    ) -> None:
        self._register(hass, state, f"{DOMAIN}_{SensorKey.EVU2_MANUAL}")
        coord = self._coord(hass)

        coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is expected
        assert coord._evu2_manual is expected

    async def test_restored_value_reaches_the_resolver(
        self, hass: HomeAssistant
    ) -> None:
        """What the SmartGrid status sensor computes its first state from."""
        from custom_components.luxtronik2.common import read_smart_grid_inputs

        self._register(hass, "on", f"{DOMAIN}_{SensorKey.EVU2_MANUAL}")
        coord = self._coord(hass)

        coord.async_restore_evu2_manual()

        assert read_smart_grid_inputs(coord.data)[1] is True

    async def test_follows_a_renamed_entity_id(self, hass: HomeAssistant) -> None:
        """Users rename entity ids; the unique id is what stays put."""
        self._register(hass, "on", "sg2_contact")
        coord = self._coord(hass)

        coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is True

    async def test_disabled_switch_is_not_restored(self, hass: HomeAssistant) -> None:
        """A disabled switch means open, not its last value.

        Otherwise it would keep steering the status with no visible entity to
        change it, until the restore cache expired it and the status changed
        again on its own.
        """
        from homeassistant.helpers import entity_registry as er

        self._register(
            hass,
            "on",
            f"{DOMAIN}_{SensorKey.EVU2_MANUAL}",
            disabled_by=er.RegistryEntryDisabler.USER,
        )
        coord = self._coord(hass)

        coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is False

    @pytest.mark.parametrize("state", ["unavailable", "unknown"])
    async def test_ignores_states_without_a_value(
        self, hass: HomeAssistant, state: str
    ) -> None:
        self._register(hass, state, f"{DOMAIN}_{SensorKey.EVU2_MANUAL}")
        coord = self._coord(hass)

        coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is False

    async def test_first_setup_has_nothing_to_restore(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coord(hass)
        coord.async_restore_evu2_manual()
        assert coord.data.evu2_manual is False

    async def test_other_models_are_left_alone(self, hass: HomeAssistant) -> None:
        self._register(hass, "on", f"{DOMAIN}_{SensorKey.EVU2_MANUAL}")
        coord = self._coord(hass, "MSW4-16")

        coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is None

    async def test_without_a_prefix_nothing_is_looked_up(
        self, hass: HomeAssistant
    ) -> None:
        """Entry-less coordinators (config flow) carry no entity prefix."""
        self._register(hass, "on", f"{DOMAIN}_{SensorKey.EVU2_MANUAL}")
        coord = make_coordinator(
            hass=hass,
            parameters={"ID_Einst_SmartGrid": "plus_minus"},
            calculations={"ID_WEB_Code_WP_akt": "MSW2-9S"},
        )
        coord._apply_evu2_manual(coord.data)

        coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is False

    async def test_smart_grid_off_at_startup_still_loads_the_setting(
        self, hass: HomeAssistant
    ) -> None:
        """Turning SG on with the select must apply the setting, not the default.

        No reload follows that select change, so the value has to be loaded at
        startup even while SG is off; whether it is applied stays the per-poll
        decision.
        """
        self._register(hass, "on", f"{DOMAIN}_{SensorKey.EVU2_MANUAL}")
        coord = self._coord(hass)
        sg_off = make_coordinator_data(
            parameters={"ID_Einst_SmartGrid": "off"},
            calculations={"ID_WEB_Code_WP_akt": "MSW2-9S"},
        )
        coord.data = sg_off
        coord._apply_evu2_manual(sg_off)

        coord.async_restore_evu2_manual()
        assert coord.data.evu2_manual is None

        sg_on = make_coordinator_data(
            parameters={"ID_Einst_SmartGrid": "plus_minus"},
            calculations={"ID_WEB_Code_WP_akt": "MSW2-9S"},
        )
        coord._apply_evu2_manual(sg_on)
        assert sg_on.evu2_manual is True

    @pytest.mark.parametrize("api", ["async_get_stored_state", "last_states"])
    async def test_reads_either_restore_state_api(
        self, hass: HomeAssistant, api: str
    ) -> None:
        """Home Assistant 2026.11 removed `last_states` for a getter (#846).

        The installed release exercises only one of the two, so both are
        faked here: each storage offers just the API of its release.
        """
        from homeassistant.core import State
        from homeassistant.helpers import entity_registry as er
        from homeassistant.helpers.restore_state import StoredState
        from homeassistant.util import dt as dt_util

        entry = er.async_get(hass).async_get_or_create(
            "switch",
            DOMAIN,
            f"switch.{DOMAIN}_{SensorKey.EVU2_MANUAL}",
            suggested_object_id=f"{DOMAIN}_{SensorKey.EVU2_MANUAL}",
        )
        entity_id = entry.entity_id
        stored = StoredState(State(entity_id, "on"), None, dt_util.utcnow())
        if api == "last_states":
            storage = MagicMock(spec=["last_states"])
            storage.last_states = {entity_id: stored}
        else:
            storage = MagicMock(spec=["async_get_stored_state"])
            storage.async_get_stored_state = MagicMock(
                side_effect={entity_id: stored}.get
            )
        coord = self._coord(hass)

        with patch(
            "custom_components.luxtronik2.coordinator.restore_state.async_get",
            return_value=storage,
        ):
            coord.async_restore_evu2_manual()

        assert coord.data.evu2_manual is True


# ===========================================================================
# Cooling counter (issue #826)
# ===========================================================================


class TestCoolingCounter:
    """Whether the controller's own cooling counter (C0066) is running.

    It decides between passive cooling and an idle heat pump, which the
    controller both reports as no_request + status line 3 heating (#404, #826).
    """

    def _poll(self, coord: LuxtronikCoordinator, seconds) -> bool:
        data = make_coordinator_data(
            calculations={"ID_WEB_Zaehler_BetrZeitKue": seconds}
        )
        coord._update_cooling_counter(data)
        return data.cooling_counter_running

    def test_first_poll_has_nothing_to_compare(self, freezer):
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        assert self._poll(coord, 10504638) is False

    def test_counter_rising_between_polls_is_running(self, freezer):
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        freezer.move_to("2026-10-09 12:00:30+00:00")
        assert self._poll(coord, 10504668) is True

    def test_counter_flat_between_polls_is_not_running(self, freezer):
        """The #826 case: the cooling counter never moved."""
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        freezer.move_to("2026-10-09 12:00:30+00:00")
        self._poll(coord, 10504668)
        freezer.move_to("2026-10-09 12:01:00+00:00")
        assert self._poll(coord, 10504668) is False

    def test_reads_within_the_same_second_keep_the_verdict(self, freezer):
        """A write's confirming reads come 0.1 s apart.

        The counter counts whole seconds, so two of those reads can return the
        same value while cooling runs. Too soon to tell is not "stopped".
        """
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        freezer.move_to("2026-10-09 12:00:30+00:00")
        self._poll(coord, 10504668)
        freezer.move_to("2026-10-09 12:00:30.300000+00:00")
        assert self._poll(coord, 10504668) is True
        # The early read did not move the baseline: the next regular poll
        # still compares against 10504668 and sees the counter rise.
        freezer.move_to("2026-10-09 12:01:00+00:00")
        assert self._poll(coord, 10504698) is True

    @pytest.mark.parametrize("glitch", [0, None])
    def test_glitch_reading_is_ignored(self, freezer, glitch):
        """A poll where every register reads 0 (seen on 7 Oct) proves nothing.

        It keeps the verdict and the baseline, so the poll after it is not
        mistaken for the counter jumping from 0 to its full value.
        """
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        freezer.move_to("2026-10-09 12:00:30+00:00")
        assert self._poll(coord, glitch) is False
        freezer.move_to("2026-10-09 12:01:00+00:00")
        assert self._poll(coord, 10504638) is False

    def test_glitch_reading_keeps_a_running_verdict(self, freezer):
        """A glitch poll during real cooling must not clear it (the #773 kind
        of one-poll flicker)."""
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        freezer.move_to("2026-10-09 12:00:30+00:00")
        assert self._poll(coord, 10504668) is True
        freezer.move_to("2026-10-09 12:01:00+00:00")
        assert self._poll(coord, 0) is True
        freezer.move_to("2026-10-09 12:01:30+00:00")
        assert self._poll(coord, 10504728) is True

    @pytest.mark.asyncio
    async def test_failed_poll_starts_the_counter_afresh(self, freezer):
        """After an outage the first good poll is a first reading again.

        Comparing it against the pre-outage reading would report cooling
        for whatever ran during the gap, though the unit may be idle now.
        """
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        coord.hass.async_add_executor_job = AsyncMock(side_effect=OSError("down"))
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()
        freezer.move_to("2026-10-09 15:00:00+00:00")
        assert self._poll(coord, 10514638) is False

    def test_lower_reading_rebaselines_without_running(self, freezer):
        """A genuine counter reset becomes the new baseline."""
        coord = make_coordinator()
        freezer.move_to("2026-10-09 12:00:00+00:00")
        self._poll(coord, 10504638)
        freezer.move_to("2026-10-09 12:00:30+00:00")
        assert self._poll(coord, 500) is False
        freezer.move_to("2026-10-09 12:01:00+00:00")
        assert self._poll(coord, 530) is True

    @pytest.mark.asyncio
    async def test_each_poll_sets_the_flag(self):
        """_async_update_data runs the tracker on the data it publishes."""
        coord = make_coordinator()
        coord.hass.async_add_executor_job = AsyncMock(return_value=None)
        with patch.object(coord, "_update_cooling_counter") as tracker:
            data = await coord._async_update_data()
        tracker.assert_called_once_with(data)


# ===========================================================================
# Stale data blocks (#906)
# ===========================================================================


class TestStaleBlocks:
    """A block the client left unparsed makes its entities unavailable.

    The coordinator passes the client's stale blocks on with the poll and
    logs each one once when it goes stale and once when it is back (quality
    scale rule log-when-unavailable).
    """

    @staticmethod
    def _coordinator():
        coord = _stub_refresh(make_coordinator())
        coord.client.parameters = {"p1": 1}
        coord.client.calculations = {"c1": 2}
        coord.client.visibilities = {"v1": 3}
        coord.client.stale_blocks = set()
        coord.hass.async_add_executor_job = AsyncMock()
        return coord

    @staticmethod
    def _records(caplog, block: str) -> list[tuple[int, str]]:
        return [
            (r.levelno, r.getMessage())
            for r in caplog.records
            if r.name == "custom_components.luxtronik2"
            and f"{block} block" in r.getMessage()
        ]

    @pytest.mark.asyncio
    async def test_poll_carries_the_stale_blocks(self):
        coord = self._coordinator()
        coord.client.stale_blocks = {"calculations"}

        data = await coord._async_update_data()

        assert data.stale_blocks == frozenset({"calculations"})

    @pytest.mark.asyncio
    async def test_clean_poll_has_no_stale_blocks(self):
        coord = self._coordinator()

        data = await coord._async_update_data()

        assert data.stale_blocks == frozenset()

    @pytest.mark.asyncio
    async def test_stale_block_is_logged_once_and_its_return_once(self, caplog):
        coord = self._coordinator()

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxtronik2"):
            for stale in ({"calculations"}, {"calculations"}, set()):
                coord.client.stale_blocks = stale
                await coord._async_update_data()

        records = self._records(caplog, "calculations")
        assert [level for level, _ in records] == [logging.INFO, logging.INFO]
        assert "unavailable" in records[0][1]
        assert "again" in records[1][1]

    @pytest.mark.asyncio
    async def test_stale_visibilities_are_not_reported(self, caplog):
        coord = self._coordinator()

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxtronik2"):
            for stale in ({"visibilities"}, set()):
                coord.client.stale_blocks = stale
                await coord._async_update_data()

        assert self._records(caplog, "visibilities") == []

    @pytest.mark.asyncio
    async def test_failed_poll_between_stale_and_clean_logs_one_return(self, caplog):
        coord = self._coordinator()
        coord.hass.async_add_executor_job = AsyncMock(
            side_effect=[None, OSError("refused"), None]
        )

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxtronik2"):
            coord.client.stale_blocks = {"calculations"}
            await coord._async_update_data()
            with pytest.raises(UpdateFailed):
                await coord._async_update_data()
            coord.client.stale_blocks = set()
            await coord._async_update_data()

        records = self._records(caplog, "calculations")
        assert [level for level, _ in records] == [logging.INFO, logging.INFO]
