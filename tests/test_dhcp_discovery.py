"""DHCP discovery against a real `hass`: what a discovered pump leads to."""

from __future__ import annotations

from collections.abc import Generator
import logging
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import (
    SOURCE_DHCP,
    ConfigEntryState,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest

from custom_components.luxtronik2.const import DEFAULT_PORT, DOMAIN
from tests.test_setup_integration import (
    FakeLuxtronikClient,
    _make_entry,
    _patch_client,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

DISCOVERED_IP = "192.168.1.200"


@pytest.fixture(name="client")
def _client(monkeypatch: pytest.MonkeyPatch) -> FakeLuxtronikClient:
    client = FakeLuxtronikClient(DISCOVERED_IP, DEFAULT_PORT, 10, 1024)
    _patch_client(monkeypatch, client)
    return client


@pytest.fixture(name="broadcast", autouse=True)
def _broadcast() -> Generator[AsyncMock]:
    """Replace the UDP broadcast search, which would use the real network."""
    with patch(
        "custom_components.luxtronik2.config_flow.LuxtronikFlowHandler._discover_devices",
        new=AsyncMock(return_value=[(DISCOVERED_IP, DEFAULT_PORT)]),
    ) as broadcast:
        yield broadcast


async def _discover(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip=DISCOVERED_IP, hostname="heatpump", macaddress="000e8c112233"
        ),
    )
    await hass.async_block_till_done()
    return result


@pytest.mark.usefixtures("client")
async def test_discovered_pump_is_added_only_after_confirmation(
    hass: HomeAssistant,
) -> None:
    """Without the form a pump was added unasked, and again after a delete (#436)."""
    result = await _discover(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert not hass.config_entries.async_entries(DOMAIN)
    # What the user recognises the pump by, on the card and in the form.
    name = result["description_placeholders"]["name"]
    assert DISCOVERED_IP in name
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["title_placeholders"] == {"name": name}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == name
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.data[CONF_HOST] == DISCOVERED_IP
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize(
    ("configured", "expected"),
    [("192.168.1.100", DISCOVERED_IP), ("heatpump.local", "heatpump.local")],
)
async def test_discovery_updates_an_ip_but_keeps_a_hostname(
    hass: HomeAssistant, configured: str, expected: str
) -> None:
    """A hostname keeps working after an IP change, so it is the user's choice."""
    entry = _make_entry(**{CONF_HOST: configured})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await _discover(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == expected


async def test_other_device_with_a_matching_mac_prefix_logs_no_warning(
    hass: HomeAssistant,
    client: FakeLuxtronikClient,
    broadcast: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The prefixes cover other Siemens and Fujitsu devices too."""
    broadcast.return_value = []
    client.fail_read = True

    result = await _discover(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert not [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.luxtronik2")
        and record.levelno >= logging.WARNING
    ]
