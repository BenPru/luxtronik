"""Harness-based integration tests using a real `hass` (I11).

Unlike the rest of the suite (MagicMock hass + fake sensor containers), these
tests run against `pytest-homeassistant-custom-component`'s real HomeAssistant
core so bugs where "HA ignores this attribute" or "a property shadows an
instance attribute" (the C2/C3/I4 class) are actually caught. Only the socket
layer is mocked: `custom_components.luxtronik2.coordinator.Luxtronik` is
replaced with `FakeLuxtronikClient`, which reuses the fake sensor containers
already defined in `tests/conftest.py`. Everything else - config entries,
entity registry, platform setup, services - runs for real.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_DEVICE_ID,
    CONF_HOST,
    CONF_PORT,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.luxtronik2.const import (
    ATTR_PARAMETER,
    ATTR_VALUE,
    CONF_HA_SENSOR_PREFIX,
    CONFIG_ENTRY_VERSION,
    DEFAULT_PORT,
    DOMAIN,
    SERVICE_WRITE,
    DeviceKey,
    SensorKey,
)
from tests.conftest import (
    DEFAULT_CALCULATIONS,
    DEFAULT_PARAMETERS,
    DEFAULT_VISIBILITIES,
    FakeSensorGroup,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


class FakeLuxtronikClient:
    """Stand-in for `lux_helper.Luxtronik` - the socket layer, and nothing else.

    Constructed with the exact keyword arguments `LuxtronikCoordinator.connect`
    passes to the real client, so it can be swapped in via a single
    `monkeypatch.setattr("custom_components.luxtronik2.coordinator.Luxtronik", ...)`.
    """

    def __init__(
        self,
        host: str,
        port: int,
        socket_timeout: float,
        max_data_length: int,
        safe: bool = False,
        parameters: dict[str, Any] | None = None,
        calculations: dict[str, Any] | None = None,
        visibilities: dict[str, Any] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.parameters = FakeSensorGroup(
            parameters if parameters is not None else DEFAULT_PARAMETERS.copy()
        )
        self.calculations = FakeSensorGroup(
            calculations if calculations is not None else DEFAULT_CALCULATIONS.copy()
        )
        self.visibilities = FakeSensorGroup(
            visibilities if visibilities is not None else DEFAULT_VISIBILITIES.copy()
        )
        self.connected = False
        self.disconnected = False
        self.fail_read = False

    def connect(self) -> None:
        self.connected = True

    def read(self) -> None:
        if self.fail_read:
            raise OSError("simulated read failure")

    def write(self) -> None:
        pass

    def disconnect(self) -> None:
        self.disconnected = True


def _patch_client(monkeypatch: pytest.MonkeyPatch, client: FakeLuxtronikClient) -> None:
    monkeypatch.setattr(
        "custom_components.luxtronik2.coordinator.Luxtronik",
        lambda **kwargs: client,
    )


def _make_entry(**data_overrides: Any) -> MockConfigEntry:
    data = {
        CONF_HOST: "192.168.1.100",
        CONF_PORT: DEFAULT_PORT,
        CONF_HA_SENSOR_PREFIX: DOMAIN,
    }
    data.update(data_overrides)
    return MockConfigEntry(domain=DOMAIN, version=CONFIG_ENTRY_VERSION, data=data)


async def test_evu_device_action_recalculates_and_survives_entry_reload(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise platform service registration, action execution and real restore data."""
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    from homeassistant.core import State
    from homeassistant.util import dt as dt_util

    from custom_components.luxtronik2.const import SensorAttrKey as SA
    from custom_components.luxtronik2.device_action import (
        async_call_action_from_config,
        async_get_actions,
        async_validate_action_config,
    )

    client = FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
    )
    _patch_client(monkeypatch, client)
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = f"sensor.{DOMAIN}_status"
    status_entry = er.async_get(hass).async_get(entity_id)
    assert status_entry is not None
    actions = await async_get_actions(hass, status_entry.device_id)
    assert len(actions) == 1
    now = datetime.now(UTC)
    yesterday = (now - timedelta(days=1)).replace(
        hour=8, minute=0, second=0, microsecond=0
    )
    history = [
        State(entity_id, value, last_changed=yesterday + timedelta(hours=offset))
        for value, offset in (("heating", 0), ("evu", 3), ("heating", 5))
    ]
    recorder = MagicMock()
    recorder.async_add_executor_job = AsyncMock(return_value={entity_id: history})
    monkeypatch.setattr(
        "custom_components.luxtronik2.sensor.get_instance", lambda _: recorder
    )
    hass.config.components.add("recorder")
    config = await async_validate_action_config(hass, actions[0])
    await async_call_action_from_config(hass, config, {}, None)
    expected_start = dt_util.as_local(history[1].last_changed).strftime("%H:%M")
    assert (
        hass.states.get(entity_id).attributes[SA.EVU_FIRST_START_TIME] == expected_start
    )
    expected_days = hass.states.get(entity_id).attributes[SA.EVU_DAYS]
    assert expected_days

    hass.config.components.remove("recorder")
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    restored = hass.states.get(entity_id)
    assert restored.attributes[SA.EVU_FIRST_START_TIME] == expected_start
    assert restored.attributes[SA.EVU_DAYS] == expected_days


async def test_evu_recalculation_by_device_skips_smart_grid_status(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device target also reaches Smart Grid Status, which must not fail the call."""
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    from homeassistant.core import State

    from custom_components.luxtronik2.const import (
        SERVICE_RECALCULATE_EVU,
        SensorAttrKey as SA,
        SensorKey,
    )

    _patch_client(
        monkeypatch,
        FakeLuxtronikClient(
            host="192.168.1.100",
            port=DEFAULT_PORT,
            socket_timeout=10,
            max_data_length=1024,
            parameters={**DEFAULT_PARAMETERS, "ID_Einst_SmartGrid": "plus_minus"},
            calculations={
                **DEFAULT_CALCULATIONS,
                "ID_WEB_EVUin": True,
                "ID_WEB_HZIO_EVU2": False,
            },
        ),
    )
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = f"sensor.{DOMAIN}_status"
    device_id = registry.async_get(entity_id).device_id
    smart_grid_id = next(
        e.entity_id
        for e in er.async_entries_for_device(registry, device_id)
        if e.translation_key == SensorKey.SMART_GRID_STATUS
    )
    assert hass.states.get(smart_grid_id).state != "unavailable"
    start = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(days=1)
    history = [
        State(entity_id, value, last_changed=start + timedelta(hours=offset))
        for value, offset in (("heating", 0), ("evu", 3), ("heating", 5))
    ]
    recorder = MagicMock()
    recorder.async_add_executor_job = AsyncMock(return_value={entity_id: history})
    monkeypatch.setattr(
        "custom_components.luxtronik2.sensor.get_instance", lambda _: recorder
    )
    hass.config.components.add("recorder")

    await hass.services.async_call(
        DOMAIN, SERVICE_RECALCULATE_EVU, {"device_id": device_id}, blocking=True
    )
    assert hass.states.get(entity_id).attributes[SA.EVU_FIRST_START_TIME]

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_RECALCULATE_EVU, {"entity_id": smart_grid_id}, blocking=True
        )


async def test_setup_entry_registers_entities_with_visibility_driven_defaults(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """async_setup_entry loads the entry and registers entities (regression net for C2).

    ID_Visi_SysEin_EVUSperre=0 makes the EVU_UNLOCKED binary sensor invisible on
    this (fake) heat pump model, so it must land in the registry disabled by
    default; a sibling entity with no visibility flag (EVU2) must stay enabled.
    """
    visibilities = DEFAULT_VISIBILITIES.copy()
    visibilities["ID_Visi_SysEin_EVUSperre"] = 0
    client = FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
        visibilities=visibilities,
    )
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED

    ent_reg = er.async_get(hass)
    invisible_entity_id = f"binary_sensor.{DOMAIN}_{SensorKey.EVU_UNLOCKED}"
    visible_entity_id = f"binary_sensor.{DOMAIN}_{SensorKey.EVU2}"

    invisible_entry = ent_reg.entities.get(invisible_entity_id)
    visible_entry = ent_reg.entities.get(visible_entity_id)
    assert invisible_entry is not None
    assert visible_entry is not None

    assert invisible_entry.unique_id == invisible_entity_id
    assert visible_entry.unique_id == visible_entity_id

    assert invisible_entry.disabled_by is not None
    assert visible_entry.disabled_by is None


async def test_failed_refresh_makes_entities_unavailable(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed coordinator refresh must surface as unavailable entities (C3-class regression net)."""
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_id = f"binary_sensor.{DOMAIN}_{SensorKey.EVU2}"
    assert hass.states.get(entity_id).state != "unavailable"

    client.fail_read = True
    coordinator = entry.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "unavailable"


async def test_number_set_native_value_writes_converted_raw_value(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A number entity's set_value service round-trips to a raw client write (I3/I4 regression net)."""
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_id = f"number.{DOMAIN}_{SensorKey.DHW_TARGET_TEMPERATURE}"
    assert hass.states.get(entity_id) is not None

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity_id, "value": 55.0},
        blocking=True,
    )
    # The write is debounced (0.5s cooldown, non-immediate) before it reaches
    # the client - the service call above only schedules it.
    await asyncio.sleep(0.6)
    await hass.async_block_till_done()

    assert client.parameters.get("ID_Soll_BWS_akt").value == 55.0
    assert float(hass.states.get(entity_id).state) == 55.0


async def test_number_temperature_state_converts_to_imperial_unit(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A temperature number entity's state respects hass's display unit (I4 regression net).

    `LuxtronikNumberEntity` used to override `state` to return
    `self._attr_native_value` unconditionally, bypassing `NumberEntity`'s
    built-in unit conversion - imperial users would see the raw Celsius
    number mislabeled as Fahrenheit.
    """
    hass.config.units = US_CUSTOMARY_SYSTEM
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_id = f"number.{DOMAIN}_{SensorKey.DHW_TARGET_TEMPERATURE}"
    state = hass.states.get(entity_id)
    assert state is not None
    # Native value is 50.0 degC (see DEFAULT_PARAMETERS["ID_Soll_BWS_akt"]).
    assert float(state.state) == pytest.approx(122.0)
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.FAHRENHEIT


async def test_unload_disconnects_client_and_unregisters_service(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unloading the only config entry disconnects the client and removes the service."""
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.services.has_service(DOMAIN, SERVICE_WRITE)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert client.disconnected is True
    assert not hass.services.has_service(DOMAIN, SERVICE_WRITE)


async def test_migration_from_v1_reaches_current_version(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Setting up a v1 entry runs the real async_migrate_entry up to CONFIG_ENTRY_VERSION (I10 regression net).

    Going through `hass.config_entries.async_setup` (rather than calling
    `async_migrate_entry` directly) matters: HA only allows
    `async_config_entry_first_refresh` - used by the v1 step's
    `connect_and_get_coordinator` call - while the entry is in
    `SETUP_IN_PROGRESS`, which only the real setup flow puts it in.
    """
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.version == CONFIG_ENTRY_VERSION
    # The v1 step hardcodes the legacy prefix "luxtronik" (not the domain
    # "luxtronik2"); later steps only fill CONF_HA_SENSOR_PREFIX in if it's
    # still absent, so a v1 entry keeps "luxtronik" through to the latest
    # version.
    assert entry.data[CONF_HA_SENSOR_PREFIX] == "luxtronik"


async def test_write_service_device_id_resolves_through_device_registry(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `write` targeted by device_id reaches the entry owning the device (#780).

    Runs HA's real single-owner lookup, which the unit tests mock: a
    sub-device (heating, domestic water, ...) parented by `via_device_id`
    must resolve like the heat pump itself, and a device of another
    integration must be refused rather than written through.
    """
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    write = AsyncMock()
    monkeypatch.setattr(entry.runtime_data, "async_write", write)

    dev_reg = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    heatpump = next(d for d in devices if d.via_device_id is None)
    sub_device = next(d for d in devices if d.via_device_id == heatpump.id)

    for device in (heatpump, sub_device):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_WRITE,
            {
                ATTR_PARAMETER: "ID_Einst_BWS_akt",
                ATTR_VALUE: 42,
                ATTR_DEVICE_ID: device.id,
            },
            blocking=True,
        )
    assert write.await_count == 2

    other_entry = MockConfigEntry(domain="other_integration")
    other_entry.add_to_hass(hass)
    other_device = dev_reg.async_get_or_create(
        config_entry_id=other_entry.entry_id, identifiers={("other_integration", "x")}
    )
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_WRITE,
            {
                ATTR_PARAMETER: "ID_Einst_BWS_akt",
                ATTR_VALUE: 42,
                ATTR_DEVICE_ID: other_device.id,
            },
            blocking=True,
        )
    assert exc_info.value.translation_key == "invalid_write_target"
    assert write.await_count == 2


async def test_empty_hot_water_device_is_removed_without_a_deprecated_lookup(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A heating-only unit drops its empty hot water device at setup.

    The lookup goes through the real device registry, so a deprecated call
    (`async_get_device`, removed in HA 2027.8) shows up in the log, or raises
    where HA cannot attribute the calling frame.
    """
    _patch_client(
        monkeypatch,
        FakeLuxtronikClient(
            host="192.168.1.100",
            port=DEFAULT_PORT,
            socket_timeout=10,
            max_data_length=1024,
            calculations={
                **DEFAULT_CALCULATIONS,
                # No DHW hours and the unwired-sensor reading: no hot water.
                "ID_WEB_Zaehler_BetrZeitBW": 0,
                "ID_WEB_Temperatur_TBW": 75.0,
                # No solar either, so nothing is left on the hot water device.
                "ID_WEB_Temperatur_TSS": 150.0,
            },
            parameters={**DEFAULT_PARAMETERS, "ID_BSTD_Solar": 0},
            visibilities={**DEFAULT_VISIBILITIES, "ID_Visi_Solar": 0},
        ),
    )
    entry = _make_entry()
    entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    # The fake client's serial registers, rendered the way the coordinator
    # builds its unique_id.
    dhw_identifier = (DOMAIN, "20230101_0ff_domestic_water")
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={dhw_identifier}
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.device_identifiers(DeviceKey.domestic_water) == {
        dhw_identifier
    }
    assert entry.runtime_data.has_domestic_water is False
    assert entry.runtime_data.has_solar is False
    assert (
        dev_reg.async_get_device_by_identifier(dhw_identifier, entry.entry_id) is None
    )
    assert "async_get_device`, which is deprecated" not in caplog.text
