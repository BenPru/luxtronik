"""Harness-based integration tests using a real `hass` (I11).

Unlike the rest of the suite (MagicMock hass + fake sensor containers), these
tests run against `pytest-homeassistant`'s real HomeAssistant
core so bugs where "HA ignores this attribute" or "a property shadows an
instance attribute" (the C2/C3/I4 class) are actually caught. Only the socket
layer is mocked: `custom_components.luxtronik2.coordinator.Luxtronik` is
replaced with `FakeLuxtronikClient`, which reuses the fake sensor containers
already defined in `tests/conftest.py`. Everything else - config entries,
entity registry, platform setup, services - runs for real.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_DEVICE_ID,
    CONF_HOST,
    CONF_PORT,
    STATE_UNAVAILABLE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.luxtronik2 import gating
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
from custom_components.luxtronik2.devices import CHILD_DEVICE_KEYS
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
        # The real client's per-poll record of unparsed blocks (#906).
        self.stale_blocks: set[str] = set()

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


async def test_evu_recalculation_by_device_and_refused_on_smart_grid_status(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The heat pump device target recalculates the EVU window.

    Smart Grid Status, which has no recorder history to recalculate, lives on
    the energy management device since #880; targeted directly it is refused.
    """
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
    smart_grid_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"sensor.{DOMAIN}_{SensorKey.SMART_GRID_STATUS}"
    )
    assert smart_grid_id is not None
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


async def test_setup_entry_ignores_visibility_flags_for_enabled_defaults(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """async_setup_entry loads the entry and registers entities (regression net for C2).

    ID_Visi_SysEin_EVUSperre=0 used to land the EVU_UNLOCKED binary sensor
    disabled; the flags read 0 with the hardware present (corpus, 2026-12), so
    it now starts enabled like its sibling.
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
    for key in (SensorKey.EVU_UNLOCKED, SensorKey.EVU2):
        registry_entry = ent_reg.entities.get(f"binary_sensor.{DOMAIN}_{key}")
        assert registry_entry is not None, key
        assert registry_entry.disabled_by is None, key


async def test_setup_enables_a_sought_sensor_the_integration_had_disabled(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install from before 2026.12 has heat source output disabled by the
    integration's old default; the one-off rule enables it during setup
    (#895), while a user's own choice stays."""
    client = FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
    )
    _patch_client(monkeypatch, client)
    entry = _make_entry()
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    by_integration = ent_reg.async_get_or_create(
        "sensor",
        DOMAIN,
        f"sensor.{DOMAIN}_{SensorKey.HEAT_SOURCE_OUTPUT_TEMPERATURE}",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    by_user = ent_reg.async_get_or_create(
        "sensor",
        DOMAIN,
        f"sensor.{DOMAIN}_{SensorKey.CURRENT_HEAT_OUTPUT}",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert ent_reg.async_get(by_integration.entity_id).disabled_by is None
    # The cleanup runs before the platforms are forwarded, so the entity is
    # added in this same setup rather than after HA's reload.
    assert hass.states.get(by_integration.entity_id) is not None
    assert (
        ent_reg.async_get(by_user.entity_id).disabled_by
        is er.RegistryEntryDisabler.USER
    )


async def test_external_return_connected_later_comes_back_enabled(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before 2026.12.11 the entry started disabled without a sensor. HA keeps
    `disabled_by` of a removed entry and restores it, so the entry must be
    enabled before the cleanup removes it."""
    client = FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
        calculations={**DEFAULT_CALCULATIONS, "ID_WEB_Temperatur_TRL_ext": 5.0},
    )
    _patch_client(monkeypatch, client)
    entry = _make_entry()
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    entity_id = ent_reg.async_get_or_create(
        "sensor",
        DOMAIN,
        f"sensor.{DOMAIN}_{SensorKey.FLOW_OUT_TEMPERATURE_EXTERNAL}",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    ).entity_id

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert ent_reg.async_get(entity_id) is None

    client.calculations = FakeSensorGroup(
        {**DEFAULT_CALCULATIONS, "ID_WEB_Temperatur_TRL_ext": 27.6}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert ent_reg.async_get(entity_id).disabled_by is None
    assert hass.states.get(entity_id).state == "27.6"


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


async def _setup_with(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, client: FakeLuxtronikClient
) -> MockConfigEntry:
    _patch_client(monkeypatch, client)
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _smart_grid_client() -> FakeLuxtronikClient:
    """Smart Grid on, so its status sensor (reads both blocks) exists."""
    return FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
        parameters={**DEFAULT_PARAMETERS, "ID_Einst_SmartGrid": "plus_minus"},
        calculations={**DEFAULT_CALCULATIONS, "ID_WEB_EVUin": True},
    )


async def test_stale_calculations_make_only_their_entities_unavailable(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A poll without usable calculations shows as a gap, not as old values (#906).

    The settings, read fine, stay available and writable. The Smart Grid
    status sensor, which reads both blocks in its own update path, follows.
    """
    client = _smart_grid_client()
    entry = await _setup_with(hass, monkeypatch, client)
    measurement = f"sensor.{DOMAIN}_{SensorKey.FLOW_IN_TEMPERATURE}"
    setting = f"number.{DOMAIN}_{SensorKey.DHW_TARGET_TEMPERATURE}"
    smart_grid = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"sensor.{DOMAIN}_{SensorKey.SMART_GRID_STATUS}"
    )
    assert smart_grid is not None
    for entity_id in (measurement, setting, smart_grid):
        assert hass.states.get(entity_id).state != STATE_UNAVAILABLE

    client.stale_blocks = {"calculations"}
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(measurement).state == STATE_UNAVAILABLE
    assert hass.states.get(smart_grid).state == STATE_UNAVAILABLE
    assert hass.states.get(setting).state != STATE_UNAVAILABLE

    client.stale_blocks = set()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(measurement).state == "30.0"
    assert hass.states.get(smart_grid).state != STATE_UNAVAILABLE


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


async def test_actions_exist_while_heat_pump_unreachable_at_startup(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both actions are registered by the integration, not by a loaded entry.

    With the heat pump offline at startup the entry stays in setup retry; the
    actions must still exist (so automations validate), and `write` says why
    it can't run instead of failing silently.
    """
    from custom_components.luxtronik2.const import SERVICE_RECALCULATE_EVU

    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )

    def _refuse() -> None:
        raise OSError("simulated connection refused")

    client.connect = _refuse  # type: ignore[method-assign]
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.services.has_service(DOMAIN, SERVICE_WRITE)
    assert hass.services.has_service(DOMAIN, SERVICE_RECALCULATE_EVU)

    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_WRITE,
            {ATTR_PARAMETER: "ID_Einst_BWS_akt", ATTR_VALUE: 42},
            blocking=True,
        )
    assert exc_info.value.translation_key == "no_loaded_entry"

    # Naming the offline heat pump says it isn't loaded, not that the id is wrong.
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_WRITE,
            {
                ATTR_PARAMETER: "ID_Einst_BWS_akt",
                ATTR_VALUE: 42,
                "config_entry_id": entry.entry_id,
            },
            blocking=True,
        )
    assert exc_info.value.translation_key == "write_target_not_loaded"
    assert exc_info.value.translation_placeholders == {
        "target": f"config_entry_id={entry.entry_id}"
    }


@pytest.mark.parametrize(
    ("fail", "error"),
    [
        ("connect", "simulated connection refused"),
        # Connected, but the first poll fails: HA wraps our translated
        # UpdateFailed in its own ConfigEntryNotReady.
        ("read", "simulated read failure"),
    ],
)
async def test_setup_retry_reason_names_the_socket_error(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, fail: str, error: str
) -> None:
    """The card shows the socket error, not a second message nested in ours."""
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    if fail == "connect":

        def _refuse() -> None:
            raise OSError("simulated connection refused")

        client.connect = _refuse  # type: ignore[method-assign]
    else:
        client.fail_read = True
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "cannot_connect"
    assert entry.error_reason_translation_placeholders == {
        "host": "192.168.1.100",
        "port": str(DEFAULT_PORT),
        "error": error,
    }


@pytest.mark.parametrize("fail", ["connect", "read"])
async def test_setup_retry_leaves_the_logging_to_home_assistant(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fail: str,
) -> None:
    """An unreachable heat pump is logged by Home Assistant's setup retry.

    HA logs each retry itself. The integration adding its own error on every
    attempt filled the log while the heat pump was off (quality scale rule
    log-when-unavailable). Both failure points: the connect is refused, or it
    succeeds and the first read fails.
    """
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    if fail == "connect":

        def _refuse() -> None:
            raise OSError("simulated connection refused")

        client.connect = _refuse  # type: ignore[method-assign]
    else:
        client.fail_read = True
    _patch_client(monkeypatch, client)

    entry = _make_entry()
    entry.add_to_hass(hass)
    with caplog.at_level(logging.DEBUG, logger="custom_components.luxtronik2"):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    ours = [
        r
        for r in caplog.records
        if r.name.startswith("custom_components.luxtronik2")
        and r.levelno >= logging.WARNING
    ]
    assert ours == []


async def _reconfigure_host(
    hass: HomeAssistant, entry: MockConfigEntry, host: str
) -> None:
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: host, CONF_PORT: DEFAULT_PORT}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()


async def test_reconfigure_reloads_a_loaded_entry_once(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The update listener reloads the entry, so the flow must not do it too."""
    _patch_client(monkeypatch, FakeLuxtronikClient("192.168.1.100", 8889, 30, 10000))
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        await _reconfigure_host(hass, entry, "192.168.1.200")

    assert entry.data[CONF_HOST] == "192.168.1.200"
    assert entry.state is ConfigEntryState.LOADED
    assert reload.call_count == 1
    assert "has an update listener" not in caplog.text


async def test_reconfigure_loads_an_entry_that_is_retrying_setup(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After an IP change setup has failed, so no update listener is registered.

    The flow has to reload the entry itself, or the new host would only be
    used at the next setup retry.
    """
    client = FakeLuxtronikClient("192.168.1.100", 8889, 30, 10000)
    _patch_client(monkeypatch, client)
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.unique_id is not None

    client.fail_read = True
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY

    client.fail_read = False
    await _reconfigure_host(hass, entry, "192.168.1.200")

    assert entry.data[CONF_HOST] == "192.168.1.200"
    assert entry.state is ConfigEntryState.LOADED


async def test_unload_disconnects_client_and_keeps_actions(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unloading the only config entry disconnects the client; the actions stay."""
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
    assert hass.services.has_service(DOMAIN, SERVICE_WRITE)


async def test_migration_from_v7_reaches_current_version(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The oldest migratable entry runs the real migration and loads.

    Goes through `hass.config_entries.async_setup` rather than calling
    `async_migrate_entry` directly, so HA's own version handling and the
    entity registry the rename steps touch are the real ones.
    """
    client = FakeLuxtronikClient(
        host="192.168.1.100", port=DEFAULT_PORT, socket_timeout=10, max_data_length=1024
    )
    _patch_client(monkeypatch, client)

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=7,
        data={
            CONF_HOST: "192.168.1.100",
            CONF_PORT: DEFAULT_PORT,
            CONF_HA_SENSOR_PREFIX: "luxtronik",
        },
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.version == CONFIG_ENTRY_VERSION
    assert entry.data[CONF_HA_SENSOR_PREFIX] == "luxtronik"


async def test_retired_entry_version_ends_in_migration_error(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 2023 entry (version 1-6) is refused instead of half-migrated."""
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

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert entry.version == 1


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


def _energy_client() -> FakeLuxtronikClient:
    """A unit with Smart Grid on, so the energy management entities exist."""
    return FakeLuxtronikClient(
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
    )


async def _setup_energy_entry(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> MockConfigEntry:
    _patch_client(monkeypatch, _energy_client())
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _device(
    hass: HomeAssistant, entry: MockConfigEntry, key: DeviceKey
) -> dr.DeviceEntry | dr.ChildDeviceEntry:
    registry = dr.async_get(hass)
    (identifier,) = entry.runtime_data.device_identifiers(key)
    if key in CHILD_DEVICE_KEYS:
        device = registry.async_get_child_device_by_identifier(
            identifier, entry.entry_id
        )
    else:
        device = registry.async_get_device_by_identifier(identifier, entry.entry_id)
    assert device is not None, key
    return device


async def test_energy_management_child_device_is_registered_under_the_heatpump(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The moved entities sit on a child device; the status sensor stays put."""
    entry = await _setup_energy_entry(hass, monkeypatch)
    heatpump = _device(hass, entry, DeviceKey.heatpump)
    energy = _device(hass, entry, DeviceKey.energy_management)
    ent_reg = er.async_get(hass)

    assert isinstance(energy, dr.ChildDeviceEntry)
    assert energy.parent_device_id == heatpump.id
    for entity_id in (
        f"binary_sensor.{DOMAIN}_{SensorKey.EVU2}",
        f"sensor.{DOMAIN}_{SensorKey.SMART_GRID_STATUS}",
        f"select.{DOMAIN}_{SensorKey.SMART_GRID_MODE}",
    ):
        entity = ent_reg.async_get(entity_id)
        assert entity is not None, entity_id
        assert entity.device_id == energy.id, entity_id
    status = ent_reg.async_get(f"sensor.{DOMAIN}_status")
    assert status is not None
    assert status.device_id == heatpump.id


async def test_existing_entity_moves_to_the_child_device_and_keeps_its_entity_id(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upgrade re-links the registry entry; no migration, no new entity."""
    _patch_client(monkeypatch, _energy_client())
    entry = _make_entry()
    entry.add_to_hass(hass)
    # The fake client's serial registers, rendered the way the coordinator
    # builds its unique_id.
    serial = "20230101_0ff"
    heatpump = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{serial}_{DeviceKey.heatpump}")},
    )
    ent_reg = er.async_get(hass)
    unique_id = f"binary_sensor.{DOMAIN}_{SensorKey.EVU2}"
    before = ent_reg.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        unique_id,
        config_entry=entry,
        device_id=heatpump.id,
        suggested_object_id="my_evu2",
    )
    assert before.entity_id == "binary_sensor.my_evu2"

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.unique_id == serial
    energy = _device(hass, entry, DeviceKey.energy_management)
    assert isinstance(energy, dr.ChildDeviceEntry)
    after = ent_reg.async_get("binary_sensor.my_evu2")
    assert after is not None
    assert after.unique_id == unique_id
    assert after.device_id == energy.id
    assert [
        e.entity_id
        for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
        if e.unique_id == unique_id
    ] == ["binary_sensor.my_evu2"]


async def test_moved_entities_inherit_the_heatpump_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child device takes its parent's area, so its entities stay in place."""
    from homeassistant.helpers import area_registry as ar

    entry = await _setup_energy_entry(hass, monkeypatch)
    heatpump = _device(hass, entry, DeviceKey.heatpump)
    area = ar.async_get(hass).async_create("Utility")
    dr.async_get(hass).async_update_device(heatpump.id, area_id=area.id)

    entity = er.async_get(hass).async_get(f"binary_sensor.{DOMAIN}_{SensorKey.EVU2}")
    assert entity is not None
    assert er.async_get_effective_area_id(hass, entity) == area.id


async def test_write_service_accepts_the_energy_management_device_id(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `write` targeted at the child device reaches its entry (#780)."""
    entry = await _setup_energy_entry(hass, monkeypatch)
    write = AsyncMock()
    monkeypatch.setattr(entry.runtime_data, "async_write", write)
    energy = _device(hass, entry, DeviceKey.energy_management)
    assert isinstance(energy, dr.ChildDeviceEntry)

    await hass.services.async_call(
        DOMAIN,
        SERVICE_WRITE,
        {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: 42,
            ATTR_DEVICE_ID: energy.id,
        },
        blocking=True,
    )
    assert write.await_count == 1


async def test_write_service_accepts_the_child_device_on_ha_2026_9(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HA 2026.9's device helper returns (None, None) for any child device.

    Child lookup in `async_get_device_and_config_entry_for_domain` only
    arrived in 2026.10; our minimum is 2026.9, so the write service resolves
    a child device itself.
    """
    entry = await _setup_energy_entry(hass, monkeypatch)
    write = AsyncMock()
    monkeypatch.setattr(entry.runtime_data, "async_write", write)
    energy = _device(hass, entry, DeviceKey.energy_management)
    monkeypatch.setattr(
        dr,
        "async_get_device_and_config_entry_for_domain",
        lambda hass, device_id, *, domain: (None, None),
    )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_WRITE,
        {
            ATTR_PARAMETER: "ID_Einst_BWS_akt",
            ATTR_VALUE: 42,
            ATTR_DEVICE_ID: energy.id,
        },
        blocking=True,
    )
    assert write.await_count == 1


_CIRCUIT_TYPE_REGISTERS = {
    1: "ID_Einst_MK1Typ_akt",
    2: "ID_Einst_MK2Typ_akt",
    3: "ID_Einst_MK3Typ_akt",
}
_CIRCUIT1_CURVES = tuple(
    f"number.{DOMAIN}_{key}"
    for key in (
        SensorKey.HEATING_CURVE_CIRCUIT1_END_TEMPERATURE,
        SensorKey.HEATING_CURVE_CIRCUIT1_PARALLEL_SHIFT_TEMPERATURE,
        SensorKey.HEATING_CURVE_CIRCUIT1_NIGHT_TEMPERATURE,
    )
)


def _circuit_client(types: dict[int, int]) -> FakeLuxtronikClient:
    """A unit with the given mixing circuits configured, by circuit number."""
    return FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
        parameters={
            **DEFAULT_PARAMETERS,
            # The circuit 1 curves and the circuit 2 cooling target, which
            # only exist when the controller returns their registers.
            "ID_Einst_HzMK1E_akt": 35.0,
            "ID_Einst_HzMK1ANH_akt": 29.0,
            "ID_Einst_HzMK1ABS_akt": 0.0,
            "ID_Sollwert_KuCft2_akt": 20.0,
            **{_CIRCUIT_TYPE_REGISTERS[mk]: value for mk, value in types.items()},
        },
        calculations={**DEFAULT_CALCULATIONS, "ID_WEB_Temperatur_TFB2": 28.0},
    )


async def _setup_circuit_entry(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    types: dict[int, int],
    entry: MockConfigEntry | None = None,
) -> tuple[MockConfigEntry, FakeLuxtronikClient]:
    client = _circuit_client(types)
    _patch_client(monkeypatch, client)
    if entry is None:
        entry = _make_entry()
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, client


def _circuit_device(
    hass: HomeAssistant, entry: MockConfigEntry, key: DeviceKey
) -> dr.ChildDeviceEntry | None:
    (identifier,) = entry.runtime_data.device_identifiers(key)
    return dr.async_get(hass).async_get_child_device_by_identifier(
        identifier, entry.entry_id
    )


def _preset_areas(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """Put the heat pump in "Utility" and heating in "Floor" before setup.

    Returns Floor's area id. The identifiers are the fake client's serial
    rendered the way the coordinator builds them.
    """
    from homeassistant.helpers import area_registry as ar

    areas = ar.async_get(hass)
    utility = areas.async_create("Utility")
    floor = areas.async_create("Floor")
    dev_reg = dr.async_get(hass)
    for suffix, area_id in (
        (DeviceKey.heatpump, utility.id),
        (DeviceKey.heating, floor.id),
    ):
        device = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"20230101_0ff_{suffix}")},
        )
        dev_reg.async_update_device(device.id, area_id=area_id)
    return floor.id


async def test_circuit_entities_sit_on_their_circuit_device(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A heating circuit hangs under heating, a cooling circuit under cooling."""
    entry, _ = await _setup_circuit_entry(hass, monkeypatch, {1: 1, 2: 3})
    heating = _device(hass, entry, DeviceKey.heating)
    cooling = _device(hass, entry, DeviceKey.cooling)
    circuit1 = _device(hass, entry, DeviceKey.mixing_circuit_1)
    circuit2 = _device(hass, entry, DeviceKey.mixing_circuit_2)
    ent_reg = er.async_get(hass)

    assert isinstance(circuit1, dr.ChildDeviceEntry)
    assert circuit1.parent_device_id == heating.id
    assert isinstance(circuit2, dr.ChildDeviceEntry)
    assert circuit2.parent_device_id == cooling.id
    for entity_id in _CIRCUIT1_CURVES:
        entity = ent_reg.async_get(entity_id)
        assert entity is not None, entity_id
        assert entity.device_id == circuit1.id, entity_id
    for entity_id in (
        f"sensor.{DOMAIN}_{SensorKey.FLOW_IN_CIRCUIT2_TEMPERATURE}",
        f"number.{DOMAIN}_{SensorKey.COOLING_TARGET_TEMPERATURE_MK2}",
    ):
        entity = ent_reg.async_get(entity_id)
        assert entity is not None, entity_id
        assert entity.device_id == circuit2.id, entity_id
    assert DeviceKey.mixing_circuit_3 not in entry.runtime_data.device_infos
    assert _circuit_device(hass, entry, DeviceKey.mixing_circuit_3) is None


async def test_existing_circuit_entity_moves_and_keeps_its_entity_id(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upgrade re-links a curve from heating to its circuit; no new entity."""
    _patch_client(monkeypatch, _circuit_client({1: 1}))
    entry = _make_entry()
    entry.add_to_hass(hass)
    heating = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"20230101_0ff_{DeviceKey.heating}")},
    )
    ent_reg = er.async_get(hass)
    unique_id = f"number.{DOMAIN}_{SensorKey.HEATING_CURVE_CIRCUIT1_END_TEMPERATURE}"
    before = ent_reg.async_get_or_create(
        "number",
        DOMAIN,
        unique_id,
        config_entry=entry,
        device_id=heating.id,
        suggested_object_id="my_curve",
    )
    assert before.entity_id == "number.my_curve"

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    circuit1 = _device(hass, entry, DeviceKey.mixing_circuit_1)
    after = ent_reg.async_get("number.my_curve")
    assert after is not None
    assert after.unique_id == unique_id
    assert after.device_id == circuit1.id
    assert [
        e.entity_id
        for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
        if e.unique_id == unique_id
    ] == ["number.my_curve"]


async def test_circuit_entities_keep_the_heating_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A heating circuit inherits the heating device's area, not the heat pump's."""
    entry = _make_entry()
    entry.add_to_hass(hass)
    floor_id = _preset_areas(hass, entry)
    await _setup_circuit_entry(hass, monkeypatch, {1: 1}, entry)

    entity = er.async_get(hass).async_get(_CIRCUIT1_CURVES[0])
    assert entity is not None
    assert er.async_get_effective_area_id(hass, entity) == floor_id


async def test_type4_circuit_takes_the_heating_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new heating/cooling circuit hangs under the heat pump in heating's area."""
    entry = _make_entry()
    entry.add_to_hass(hass)
    floor_id = _preset_areas(hass, entry)
    await _setup_circuit_entry(hass, monkeypatch, {1: 4}, entry)

    circuit1 = _device(hass, entry, DeviceKey.mixing_circuit_1)
    assert isinstance(circuit1, dr.ChildDeviceEntry)
    assert circuit1.parent_device_id == _device(hass, entry, DeviceKey.heatpump).id
    assert circuit1.area_id == floor_id


async def test_unconfigured_circuit_device_is_pruned(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A circuit the installer switched off loses its device and entities."""
    entry, client = await _setup_circuit_entry(hass, monkeypatch, {1: 1})
    circuit1 = _device(hass, entry, DeviceKey.mixing_circuit_1)

    client.parameters.set("ID_Einst_MK1Typ_akt", 0)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert _circuit_device(hass, entry, DeviceKey.mixing_circuit_1) is None
    ent_reg = er.async_get(hass)
    assert er.async_entries_for_device(ent_reg, circuit1.id) == []
    for entity_id in _CIRCUIT1_CURVES:
        assert ent_reg.async_get(entity_id) is None, entity_id


async def test_type_change_keeps_entity_ids(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching a circuit to heating/cooling moves it under the heat pump.

    HA cannot reparent a child device, so the old one is removed and its
    entities re-created on the new one, under the same entity IDs.
    """
    entry, client = await _setup_circuit_entry(hass, monkeypatch, {1: 1})

    client.parameters.set("ID_Einst_MK1Typ_akt", 4)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    circuit1 = _device(hass, entry, DeviceKey.mixing_circuit_1)
    assert isinstance(circuit1, dr.ChildDeviceEntry)
    assert circuit1.parent_device_id == _device(hass, entry, DeviceKey.heatpump).id
    ent_reg = er.async_get(hass)
    for entity_id in _CIRCUIT1_CURVES:
        entity = ent_reg.async_get(entity_id)
        assert entity is not None, entity_id
        assert entity.device_id == circuit1.id, entity_id


async def test_type_change_keeps_customisations_and_the_user_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A type change re-creates the circuit device, but HA restores it.

    The removed child device is stored as deleted and comes back with the
    same id, area and name; its entities come back with their customised
    entity IDs and names. The type 4 heating-area copy must not overwrite
    an area the user set, even though heating sits in a different area.
    """
    from homeassistant.helpers import area_registry as ar

    entry = _make_entry()
    entry.add_to_hass(hass)
    floor_id = _preset_areas(hass, entry)
    entry, client = await _setup_circuit_entry(hass, monkeypatch, {1: 1}, entry)
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    ent_reg.async_update_entity(
        _CIRCUIT1_CURVES[0], new_entity_id="number.my_curve", name="My curve"
    )
    circuit1 = _device(hass, entry, DeviceKey.mixing_circuit_1)
    attic = ar.async_get(hass).async_create("Attic")
    dev_reg.async_update_child_device(circuit1.id, area_id=attic.id)
    assert attic.id != floor_id

    client.parameters.set("ID_Einst_MK1Typ_akt", 4)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    restored = _device(hass, entry, DeviceKey.mixing_circuit_1)
    assert isinstance(restored, dr.ChildDeviceEntry)
    assert restored.parent_device_id == _device(hass, entry, DeviceKey.heatpump).id
    assert restored.id == circuit1.id
    assert restored.area_id == attic.id
    entity = ent_reg.async_get("number.my_curve")
    assert entity is not None
    assert entity.name == "My curve"
    assert entity.device_id == restored.id
    assert ent_reg.async_get(_CIRCUIT1_CURVES[0]) is None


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
    assert gating.has_solar(entry.runtime_data) is False
    assert (
        dev_reg.async_get_device_by_identifier(dhw_identifier, entry.entry_id) is None
    )
    assert "async_get_device`, which is deprecated" not in caplog.text


def _short_block_client(**overrides: Any) -> FakeLuxtronikClient:
    """A unit whose blocks end before the Smart Grid and heat-meter registers.

    A short block (V1.73: 1021 parameters, 183 calculations) leaves those
    registers defined but reading None, and `key_exists` still says yes for
    them because they lie inside upstream's definition range (#765).
    """
    parameters = {
        **DEFAULT_PARAMETERS,
        "ID_Einst_SmartGrid": None,
        "ID_Waermemenge_ZWE": None,
        "SECOND_HEAT_GENERATOR_AMOUNT_COUNTER": None,
    }
    calculations = {**DEFAULT_CALCULATIONS, "ID_WEB_HZIO_EVU2": None}
    parameters.update(overrides)
    return FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
        parameters=parameters,
        calculations=calculations,
    )


async def test_short_block_creates_no_smart_grid_status_or_heat_generator_total(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither has a register of its own to gate on, so their setup must ask
    for a returned value rather than `key_exists`, or both sit unavailable.
    """
    _patch_client(monkeypatch, _short_block_client())
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    created = [
        entity_id
        for entity_id in (
            f"sensor.{DOMAIN}_{SensorKey.SMART_GRID_STATUS}",
            f"sensor.{DOMAIN}_{SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY}",
            f"select.{DOMAIN}_{SensorKey.SMART_GRID_MODE}",
            f"binary_sensor.{DOMAIN}_{SensorKey.EVU2}",
        )
        if ent_reg.async_get(entity_id) is not None
    ]
    assert created == []


async def test_one_returned_summand_still_creates_the_heat_generator_total(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A controller predating the second counter keeps its total (P1059 alone)."""
    _patch_client(monkeypatch, _short_block_client(ID_Waermemenge_ZWE=37539))
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (
        er.async_get(hass).async_get(
            f"sensor.{DOMAIN}_{SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY}"
        )
        is not None
    )


def _dhw_client() -> FakeLuxtronikClient:
    """A unit with hot water, a circulation pump output (ZIP) and solar."""
    return FakeLuxtronikClient(
        host="192.168.1.100",
        port=DEFAULT_PORT,
        socket_timeout=10,
        max_data_length=1024,
        parameters={
            **DEFAULT_PARAMETERS,
            "ID_Einst_BWZIP_akt": 0,
            # The circulation registers, which only exist when returned.
            "ID_Einst_SuZIP_akt": 0,
            "ID_Einst_Zirk_Ein_akt": 5,
            "ID_Einst_Zirk_Aus_akt": 15,
        },
        calculations={**DEFAULT_CALCULATIONS, "ID_WEB_Temperatur_TSS": 40.0},
    )


async def test_circulation_and_solar_devices_sit_under_hot_water(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_client(monkeypatch, _dhw_client())
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    dhw = _device(hass, entry, DeviceKey.domestic_water)
    circulation = _device(hass, entry, DeviceKey.circulation_pump)
    solar = _device(hass, entry, DeviceKey.solar)
    assert isinstance(circulation, dr.ChildDeviceEntry)
    assert circulation.parent_device_id == dhw.id
    assert isinstance(solar, dr.ChildDeviceEntry)
    assert solar.parent_device_id == dhw.id
    ent_reg = er.async_get(hass)
    for entity_id, device in (
        (f"number.{DOMAIN}_{SensorKey.CIRCULATION_ON_TIME}", circulation),
        (f"select.{DOMAIN}_{SensorKey.TIMER_CIRCULATION_PROGRAM}", circulation),
        (f"sensor.{DOMAIN}_{SensorKey.SOLAR_BUFFER_TEMPERATURE}", solar),
    ):
        entity = ent_reg.async_get(entity_id)
        assert entity is not None, entity_id
        assert entity.device_id == device.id, entity_id


async def test_existing_dhw_entity_moves_to_the_circulation_device_and_keeps_its_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upgrade re-links the entry; the child inherits hot water's area."""
    from homeassistant.helpers import area_registry as ar

    _patch_client(monkeypatch, _dhw_client())
    entry = _make_entry()
    entry.add_to_hass(hass)
    bathroom = ar.async_get(hass).async_create("Bathroom")
    dev_reg = dr.async_get(hass)
    dhw_before = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"20230101_0ff_{DeviceKey.domestic_water}")},
    )
    dev_reg.async_update_device(dhw_before.id, area_id=bathroom.id)
    ent_reg = er.async_get(hass)
    unique_id = f"select.{DOMAIN}_{SensorKey.TIMER_CIRCULATION_PROGRAM}"
    before = ent_reg.async_get_or_create(
        "select",
        DOMAIN,
        unique_id,
        config_entry=entry,
        device_id=dhw_before.id,
        suggested_object_id="my_circulation_program",
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    circulation = _device(hass, entry, DeviceKey.circulation_pump)
    assert isinstance(circulation, dr.ChildDeviceEntry)
    after = ent_reg.async_get(before.entity_id)
    assert after is not None
    assert after.unique_id == unique_id
    assert after.device_id == circulation.id
    assert er.async_get_effective_area_id(hass, after) == bathroom.id
