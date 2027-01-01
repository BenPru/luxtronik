"""Tests for custom_components.luxtronik2.lux_helper."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import struct
import time
from unittest.mock import MagicMock, patch

import pytest

from custom_components.luxtronik2.const import DEFAULT_MAX_DATA_LENGTH, DEFAULT_PORT
from custom_components.luxtronik2.lux_helper import (
    LUXTRONIK_DISCOVERY_MAGIC_PACKET,
    LUXTRONIK_DISCOVERY_PORTS,
    LUXTRONIK_DISCOVERY_RESPONSE_PREFIX,
    LUXTRONIK_WRITE_ACK_TIMEOUT,
    Luxtronik,
    _is_socket_closed,
    discover,
    get_firmware_download_id,
    get_manufacturer_by_model,
    get_manufacturer_firmware_url_by_model,
)
from custom_components.luxtronik2.lux_overrides import isolate_instance_data

# ===========================================================================
# get_manufacturer_by_model
# ===========================================================================


class TestGetManufacturerByModel:
    def test_none_model(self):
        assert get_manufacturer_by_model(None) is None

    def test_novelan_model(self):
        assert get_manufacturer_by_model("BW something") == "Novelan"
        assert get_manufacturer_by_model("LA 12") == "Novelan"
        assert get_manufacturer_by_model("LD5") == "Novelan"
        # A Novelan LAD 9 (#983)
        assert get_manufacturer_by_model("E-LD9") == "Novelan"
        assert get_manufacturer_by_model("LI test") == "Novelan"
        assert get_manufacturer_by_model("SI model") == "Novelan"
        assert get_manufacturer_by_model("ZLW x") == "Novelan"

    def test_alpha_innotec_model(self):
        assert get_manufacturer_by_model("LWP 10") == "Alpha Innotec"
        assert get_manufacturer_by_model("LWV x") == "Alpha Innotec"
        assert get_manufacturer_by_model("MSW 6") == "Alpha Innotec"
        assert get_manufacturer_by_model("SWC model") == "Alpha Innotec"
        assert get_manufacturer_by_model("SWP test") == "Alpha Innotec"
        # LP16V = alpha innotec Hybrox 16 (#819)
        assert get_manufacturer_by_model("LP16V") == "Alpha Innotec"
        # Newer LP models from the firmware type table (codes 91-96, 101-102)
        assert get_manufacturer_by_model("LPI4V") == "Alpha Innotec"
        assert get_manufacturer_by_model("LP8V_SE") == "Alpha Innotec"
        # alira LWC and alterra WZS compact units, seen on V1 firmware
        assert get_manufacturer_by_model("LWC407") == "Alpha Innotec"
        assert get_manufacturer_by_model("LWC") == "Alpha Innotec"
        assert get_manufacturer_by_model("WZS") == "Alpha Innotec"

    def test_buderus_firmware_wins_over_model(self):
        """B firmware is the Buderus line (#471, #900); the same LWC407 model
        code runs on Alpha Innotec V firmware, so the firmware decides."""
        assert get_manufacturer_by_model("LWC407", "B1.52") == "Buderus"
        assert get_manufacturer_by_model("LWC407", "V1.90.0") == "Alpha Innotec"
        assert get_manufacturer_by_model(None, "B1.62B") == "Buderus"
        assert get_manufacturer_by_model("", "B1.62B") == "Buderus"

    def test_unknown_model(self):
        assert get_manufacturer_by_model("UNKNOWN") is None
        assert get_manufacturer_by_model("XYZ") is None

    def test_sp_models_have_no_manufacturer_yet(self):
        """SP4V-SP16V (codes 97-100) come from the firmware type table only;
        no unit has confirmed their brand, so they stay unmapped."""
        assert get_manufacturer_by_model("SP4V") is None


# ===========================================================================
# get_firmware_download_id
# ===========================================================================


class TestGetFirmwareDownloadId:
    def test_none_version(self):
        assert get_firmware_download_id(None) is None

    def test_v1(self):
        assert get_firmware_download_id("V1.88.3") == 0

    def test_v2(self):
        assert get_firmware_download_id("V2.88.1") == 1

    def test_v3(self):
        assert get_firmware_download_id("V3.90.1") == 2

    def test_v4(self):
        assert get_firmware_download_id("V4.0.0") == 3

    def test_f1(self):
        assert get_firmware_download_id("F1.0.0") == 4

    def test_wwb1(self):
        assert get_firmware_download_id("WWB1.0.0") == 5

    def test_smo(self):
        assert get_firmware_download_id("smo") == 6

    def test_unknown(self):
        assert get_firmware_download_id("X1.0.0") is None


# ===========================================================================
# get_manufacturer_firmware_url_by_model
# ===========================================================================


class TestGetManufacturerFirmwareUrlByModel:
    def test_none_model_uses_default(self):
        url = get_manufacturer_firmware_url_by_model(None, 42)
        assert "layout=42" in url

    def test_alpha_innotec(self):
        url = get_manufacturer_firmware_url_by_model("LWP 10", 0)
        assert "layout=1" in url
        url = get_manufacturer_firmware_url_by_model("LP16V", 0)
        assert "layout=1" in url

    def test_novelan(self):
        url = get_manufacturer_firmware_url_by_model("BW model", 0)
        assert "layout=2" in url

    def test_other_known(self):
        url = get_manufacturer_firmware_url_by_model("CB model", 0)
        assert "layout=3" in url

    def test_unknown_model(self):
        url = get_manufacturer_firmware_url_by_model("XYZ", 0)
        assert "layout=0" in url


# ===========================================================================
# Luxtronik class
# ===========================================================================


class TestLuxtronikClient:
    def test_init(self):
        client = Luxtronik(
            host="192.168.1.100",
            port=DEFAULT_PORT,
            socket_timeout=10.0,
            max_data_length=DEFAULT_MAX_DATA_LENGTH,
        )
        assert client._host == "192.168.1.100"
        assert client._port == DEFAULT_PORT
        assert client._socket_timeout == 10.0
        assert client._max_data_length == DEFAULT_MAX_DATA_LENGTH
        assert client._socket is None

    def test_init_safe_mode(self):
        client = Luxtronik(
            host="localhost",
            port=DEFAULT_PORT,
            socket_timeout=10.0,
            max_data_length=DEFAULT_MAX_DATA_LENGTH,
            safe=True,
        )
        # safe mode should be passed through to Parameters
        assert client.parameters is not None

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_connect_success(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client.connect()

        mock_sock.settimeout.assert_called_with(10.0)
        mock_sock.connect.assert_called_with(("192.168.1.100", DEFAULT_PORT))

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_connect_failure(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_sock.connect.side_effect = TimeoutError("timeout")
        mock_socket_class.return_value = mock_sock

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        with pytest.raises(TimeoutError):
            client.connect()

    def test_disconnect_when_no_socket(self):
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._disconnect()  # should not raise

    @patch(
        "custom_components.luxtronik2.lux_helper._is_socket_closed", return_value=False
    )
    def test_public_disconnect_closes_socket(self, mock_is_closed):
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        client._socket = mock_sock

        client.disconnect()

        mock_sock.close.assert_called_once()
        assert client._socket is None

    @patch(
        "custom_components.luxtronik2.lux_helper._is_socket_closed", return_value=False
    )
    def test_disconnect_closes_socket(self, mock_is_closed):
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        client._socket = mock_sock

        client._disconnect()

        mock_sock.close.assert_called_once()
        assert client._socket is None

    @patch(
        "custom_components.luxtronik2.lux_helper._is_socket_closed", return_value=True
    )
    def test_disconnect_already_closed_socket(self, mock_is_closed):
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        client._socket = mock_sock

        client._disconnect()

        mock_sock.close.assert_not_called()
        assert client._socket is None

    def test_destructor(self):
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        # Just ensure __del__ doesn't raise
        client.__del__()

    def test_destructor_swallows_disconnect_errors(self):
        """M10: __del__ can run during GC/interpreter shutdown on any thread;
        a failure there must not raise, only best-effort cleanup."""
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        with patch.object(client, "_disconnect", side_effect=RuntimeError("boom")):
            client.__del__()  # must not raise


# ===========================================================================
# discover
# ===========================================================================


class _ExclusivePortSocket:
    """A UDP socket stand-in whose port, as in the OS, has one owner at a time."""

    _bound: set[int] = set()

    def __init__(self, *_args: object) -> None:
        self._port: int | None = None

    def setsockopt(self, *_args: object) -> None:
        pass

    def settimeout(self, _timeout: float) -> None:
        pass

    def bind(self, address: tuple[str, int]) -> None:
        if address[1] in self._bound:
            raise OSError("address already in use")
        self._port = address[1]
        self._bound.add(self._port)

    def sendto(self, *_args: object) -> None:
        pass

    def recvfrom(self, _size: int) -> tuple[bytes, tuple[str, int]]:
        time.sleep(0.02)
        raise TimeoutError

    def close(self) -> None:
        if self._port is not None:
            self._bound.remove(self._port)


class TestDiscover:
    def test_simultaneous_searches_take_turns(self):
        """Every discovered heat pump starts its own search on the same ports."""
        with (
            patch(
                "custom_components.luxtronik2.lux_helper.socket.socket",
                _ExclusivePortSocket,
            ),
            ThreadPoolExecutor(3) as executor,
        ):
            searches = [executor.submit(discover) for _ in range(3)]
            assert [search.result() for search in searches] == [[], [], []]

    @pytest.mark.parametrize("held_port", LUXTRONIK_DISCOVERY_PORTS)
    def test_a_port_in_use_does_not_hide_a_heat_pump_on_the_other(self, held_port):
        """A BACnet program holds 47808; only the search knows about port 8888."""

        class AnsweringSocket(_ExclusivePortSocket):
            _bound = {held_port}
            _answered = False

            def recvfrom(self, size: int) -> tuple[bytes, tuple[str, int]]:
                if self._answered:
                    return super().recvfrom(size)
                self._answered = True
                answer = f"{LUXTRONIK_DISCOVERY_RESPONSE_PREFIX}8888;"
                return answer.encode(), ("192.168.1.100", 4444)

        with patch(
            "custom_components.luxtronik2.lux_helper.socket.socket", AnsweringSocket
        ):
            assert discover() == [("192.168.1.100", 8888)]

    def test_a_failed_search_frees_its_port_and_reports_the_error(self):
        """The next search in line binds the same port right away."""

        class UnreachableSocket(_ExclusivePortSocket):
            _bound: set[int] = set()

            def sendto(self, *_args: object) -> None:
                raise OSError("network is unreachable")

        with (
            patch(
                "custom_components.luxtronik2.lux_helper.socket.socket",
                UnreachableSocket,
            ),
            pytest.raises(OSError, match="network is unreachable"),
        ):
            discover()
        assert not UnreachableSocket._bound

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_discover_finds_heatpump(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        response = f"{LUXTRONIK_DISCOVERY_RESPONSE_PREFIX}8889;".encode()

        # First call returns what we sent (should be skipped), second returns valid response, third times out
        call_count = 0

        def recv_side_effect(size):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return LUXTRONIK_DISCOVERY_MAGIC_PACKET.encode(), (
                    "192.168.1.100",
                    4444,
                )
            elif call_count == 2:
                return response, ("192.168.1.100", 4444)
            raise TimeoutError

        mock_sock.recvfrom = recv_side_effect

        results = discover()
        assert ("192.168.1.100", 8889) in results

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_discover_timeout_no_results(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recvfrom.side_effect = TimeoutError

        results = discover()
        assert results == []

    @patch("custom_components.luxtronik2.lux_helper.socket")
    def test_discovery_valid_port(self, mock_socket_module):
        sock_instance = MagicMock()
        mock_socket_module.socket.return_value = sock_instance
        mock_socket_module.AF_INET = 2
        mock_socket_module.SOCK_DGRAM = 2
        mock_socket_module.IPPROTO_UDP = 17
        mock_socket_module.SOL_SOCKET = 1
        mock_socket_module.SO_BROADCAST = 6

        magic_packet = "2000;111;1;\x00"
        valid_response = f"{LUXTRONIK_DISCOVERY_RESPONSE_PREFIX}8888;"
        sock_instance.recvfrom.side_effect = [
            (magic_packet.encode(), ("192.168.1.1", 4444)),
            (valid_response.encode(), ("192.168.1.200", 4444)),
            TimeoutError(),
            TimeoutError(),  # second port
        ]

        results = discover()
        assert ("192.168.1.200", 8888) in results

    @patch("custom_components.luxtronik2.lux_helper.socket")
    def test_discovery_invalid_port(self, mock_socket_module):
        sock_instance = MagicMock()
        mock_socket_module.socket.return_value = sock_instance
        mock_socket_module.AF_INET = 2
        mock_socket_module.SOCK_DGRAM = 2
        mock_socket_module.IPPROTO_UDP = 17
        mock_socket_module.SOL_SOCKET = 1
        mock_socket_module.SO_BROADCAST = 6

        valid_response = f"{LUXTRONIK_DISCOVERY_RESPONSE_PREFIX}not_a_port;"
        sock_instance.recvfrom.side_effect = [
            (valid_response.encode(), ("192.168.1.200", 4444)),
            TimeoutError(),
            TimeoutError(),
        ]

        results = discover()
        assert len([r for r in results if r[0] == "192.168.1.200"]) == 0

    @patch("custom_components.luxtronik2.lux_helper.socket")
    def test_discovery_invalid_response_prefix(self, mock_socket_module):
        sock_instance = MagicMock()
        mock_socket_module.socket.return_value = sock_instance
        mock_socket_module.AF_INET = 2
        mock_socket_module.SOCK_DGRAM = 2
        mock_socket_module.IPPROTO_UDP = 17
        mock_socket_module.SOL_SOCKET = 1
        mock_socket_module.SO_BROADCAST = 6

        invalid_response = "9999;222;garbage;"
        sock_instance.recvfrom.side_effect = [
            (invalid_response.encode(), ("192.168.1.200", 4444)),
            TimeoutError(),
            TimeoutError(),
        ]

        results = discover()
        assert ("192.168.1.200", None) not in results

    @patch("custom_components.luxtronik2.lux_helper.socket")
    def test_discover_default_uses_global_broadcast(self, mock_socket_module):
        """Without an explicit address list, sendto targets 255.255.255.255."""
        sock_instance = MagicMock()
        mock_socket_module.socket.return_value = sock_instance
        mock_socket_module.AF_INET = 2
        mock_socket_module.SOCK_DGRAM = 2
        mock_socket_module.IPPROTO_UDP = 17
        mock_socket_module.SOL_SOCKET = 1
        mock_socket_module.SO_BROADCAST = 6
        sock_instance.recvfrom.side_effect = TimeoutError

        discover()

        target_addrs = {call.args[1][0] for call in sock_instance.sendto.call_args_list}
        assert target_addrs == {"255.255.255.255"}

    @patch("custom_components.luxtronik2.lux_helper.socket")
    def test_discover_broadcasts_on_every_supplied_address(self, mock_socket_module):
        """Per-interface broadcasts: each address gets the magic packet on each port."""
        sock_instance = MagicMock()
        mock_socket_module.socket.return_value = sock_instance
        mock_socket_module.AF_INET = 2
        mock_socket_module.SOCK_DGRAM = 2
        mock_socket_module.IPPROTO_UDP = 17
        mock_socket_module.SOL_SOCKET = 1
        mock_socket_module.SO_BROADCAST = 6
        sock_instance.recvfrom.side_effect = TimeoutError

        broadcasts = ["192.168.1.255", "192.168.120.255", "10.0.0.255"]
        discover(broadcast_addresses=broadcasts)

        # Each address should appear at least once per broadcast port.
        target_addrs = [call.args[1][0] for call in sock_instance.sendto.call_args_list]
        for addr in broadcasts:
            assert target_addrs.count(addr) >= 1, (
                f"{addr} was not broadcast to; calls: {target_addrs}"
            )
        # No fallback to 255.255.255.255 when explicit list is supplied.
        assert "255.255.255.255" not in target_addrs

    @patch("custom_components.luxtronik2.lux_helper.socket")
    def test_discover_empty_address_list_falls_back_to_global(self, mock_socket_module):
        """An empty list is treated like None: fall back to 255.255.255.255."""
        sock_instance = MagicMock()
        mock_socket_module.socket.return_value = sock_instance
        mock_socket_module.AF_INET = 2
        mock_socket_module.SOCK_DGRAM = 2
        mock_socket_module.IPPROTO_UDP = 17
        mock_socket_module.SOL_SOCKET = 1
        mock_socket_module.SO_BROADCAST = 6
        sock_instance.recvfrom.side_effect = TimeoutError

        discover(broadcast_addresses=[])

        target_addrs = {call.args[1][0] for call in sock_instance.sendto.call_args_list}
        assert target_addrs == {"255.255.255.255"}


# ===========================================================================
# _is_socket_closed
# ===========================================================================


class TestIsSocketClosed:
    def test_negative_fileno(self):
        sock = MagicMock()
        sock.fileno.return_value = -1
        assert _is_socket_closed(sock) is True

    def test_fileno_exception(self):
        sock = MagicMock()
        sock.fileno.side_effect = RuntimeError("bad fd")
        assert _is_socket_closed(sock) is True

    def test_recv_empty_data_means_closed(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.recv.return_value = b""
        assert _is_socket_closed(sock) is True

    def test_recv_blocking_io_means_open(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.recv.side_effect = BlockingIOError
        assert _is_socket_closed(sock) is False

    def test_recv_connection_reset_means_closed(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.recv.side_effect = ConnectionResetError
        assert _is_socket_closed(sock) is True

    def test_recv_os_error_107_means_closed(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.recv.side_effect = OSError(107, "not connected")
        assert _is_socket_closed(sock) is True

    def test_recv_other_os_error_means_open(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.recv.side_effect = OSError(99, "other")
        assert _is_socket_closed(sock) is False

    def test_generic_exception_returns_false(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.gettimeout.return_value = 5.0
        sock.recv.side_effect = RuntimeError("unexpected")
        result = _is_socket_closed(sock)
        assert result is False
        sock.settimeout.assert_called_with(5.0)

    def test_timeout_restored_after_blocking_io_error(self):
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.gettimeout.return_value = 10.0
        sock.recv.side_effect = BlockingIOError()
        result = _is_socket_closed(sock)
        assert result is False
        sock.settimeout.assert_called_with(10.0)

    def test_recv_returns_data_means_open(self):
        """When recv returns non-empty data, socket is open (return False after finally)."""
        sock = MagicMock()
        sock.fileno.return_value = 3
        sock.gettimeout.return_value = 5.0
        sock.recv.return_value = b"\x01\x02"
        result = _is_socket_closed(sock)
        assert result is False
        sock.settimeout.assert_called_with(5.0)


# ===========================================================================
# Luxtronik._read_write / _write
# ===========================================================================


class TestLuxtronikReadWrite:
    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_unreachable_controller_logs_no_error(self, mock_socket_class, caplog):
        """A heat pump that is off the network fails to connect on every poll.
        The coordinator reports that (at info level, once per outage), so the
        client must not add an error line per poll."""
        mock_socket_class.return_value.connect.side_effect = ConnectionRefusedError(
            "refused"
        )
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)

        with caplog.at_level(logging.DEBUG), pytest.raises(ConnectionRefusedError):
            client.connect()

        assert client._socket is None
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_write_os_error_disconnects(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock

        # Make _read raise OSError
        with (
            patch.object(client, "_read", side_effect=OSError("socket err")),
            pytest.raises(OSError),
        ):
            client._read_write(write=False)

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_write_struct_error_disconnects(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock

        with (
            patch.object(client, "_read", side_effect=struct.error("bad data")),
            pytest.raises(struct.error),
        ):
            client._read_write(write=False)

    def test_write_does_not_read_back(self):
        """A write must not drag a full read (~1900 values) along with it: the
        coordinator refreshes straight afterwards to confirm the write, so the
        client-side read is discarded work and doubles the socket traffic of
        every write. Upstream's write() reads nothing either."""
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)

        with (
            patch.object(client, "connect"),
            patch.object(client, "_write") as mock_write,
            patch.object(client, "_read") as mock_read,
        ):
            client._read_write(write=True)

        mock_write.assert_called_once()
        mock_read.assert_not_called()

    def test_read_still_reads(self):
        """The read path must be unaffected: it reads and never writes."""
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)

        with (
            patch.object(client, "connect"),
            patch.object(client, "_write") as mock_write,
            patch.object(client, "_read") as mock_read,
        ):
            client._read_write(write=False)

        mock_read.assert_called_once()
        mock_write.assert_not_called()

    def test_write_no_socket_raises(self):
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = None
        with pytest.raises(OSError, match="Cannot write"):
            client._write()

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_reads_the_ack_under_a_short_timeout(self, mock_socket_class):
        """The ack is 8 bytes, so it must not inherit the connection timeout.

        A controller that reboots on a write (issue #761) never sends the ack
        at all. Waiting out the full connection timeout for those 8 bytes
        stalls the write for a minute and blocks Home Assistant's startup,
        where a few seconds is already far more than a healthy controller
        needs.
        """
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        effective: list[float | None] = [60.0]
        timeouts_while_reading_the_ack: list[float | None] = []
        mock_sock.settimeout.side_effect = lambda value: effective.__setitem__(0, value)

        def recv(_size):
            timeouts_while_reading_the_ack.append(effective[0])
            return struct.pack(
                ">i", 3002 if len(timeouts_while_reading_the_ack) == 1 else 1
            )

        mock_sock.recv.side_effect = recv

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 60.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        client._write()

        assert timeouts_while_reading_the_ack == [
            LUXTRONIK_WRITE_ACK_TIMEOUT,
            LUXTRONIK_WRITE_ACK_TIMEOUT,
        ]

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_restores_the_connection_timeout_after_the_ack(
        self, mock_socket_class
    ):
        """The short timeout covers the ack only.

        The polling reads share this socket and move ~1900 values, so leaving
        the ack's few seconds in place would make every later read far more
        fragile than the user's configured timeout allows.
        """
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 1),
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 60.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        client._write()

        assert [call[0][0] for call in mock_sock.settimeout.call_args_list] == [
            LUXTRONIK_WRITE_ACK_TIMEOUT,
            60.0,
        ]

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_never_waits_longer_for_the_ack_than_configured(
        self, mock_socket_class
    ):
        """The ack timeout is a ceiling, not a floor.

        The connection timeout is user-configurable, and someone who lowered
        it below the ack timeout asked for a shorter wait, not a longer one.
        """
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        # Seeded with a sentinel, not the expected value: seeding 2.0 would
        # let an implementation that never calls settimeout at all pass.
        effective: list[float | None] = [None]
        timeouts_while_reading_the_ack: list[float | None] = []
        mock_sock.settimeout.side_effect = lambda value: effective.__setitem__(0, value)

        def recv(_size):
            timeouts_while_reading_the_ack.append(effective[0])
            return struct.pack(
                ">i", 3002 if len(timeouts_while_reading_the_ack) == 1 else 1
            )

        mock_sock.recv.side_effect = recv

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 2.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        client._write()

        assert timeouts_while_reading_the_ack == [2.0, 2.0]

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_names_the_ack_timeout_when_no_ack_arrives(self, mock_socket_class):
        """A hard-coded threshold must say when it is the one that fired.

        `_read_write` deliberately does not log, so without this the failure
        reaches the user as a bare "timed out" - indistinguishable from a poll
        or connect timeout. Since 5 s is our choice rather than the user's
        configured value, a controller that acks more slowly than we assumed
        would otherwise produce an undiagnosable regression report.
        """
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = TimeoutError("timed out")

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 60.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        with pytest.raises(
            TimeoutError,
            match=r"No write acknowledgement for parameter 1 within 5\.0s",
        ):
            client._write()

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_sends_parameters(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        # The ack is the echoed command followed by the echoed parameter index.
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 1),
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        client._write()

        mock_sock.sendall.assert_called_once()
        assert client.parameters.queue == {}

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_skips_invalid_params(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {"bad_key": "bad_val"}

        client._write()

        mock_sock.sendall.assert_not_called()

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_warns_when_ack_echoes_unexpected_index(
        self, mock_socket_class, caplog
    ):
        """The controller acks a 3002 write by echoing the parameter index. An
        echo for a different index means the socket stream has desynced, so
        every following read is misaligned garbage - that must not pass
        silently."""
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 999),  # echo for a parameter we did not write
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        with caplog.at_level(logging.WARNING):
            client._write()

        assert any(
            record.levelno == logging.WARNING and "999" in record.getMessage()
            for record in caplog.records
        )

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_does_not_warn_when_ack_echoes_written_index(
        self, mock_socket_class, caplog
    ):
        """A correct ack echoes back the index just written - the normal case,
        which must stay quiet."""
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 1),  # echo matches the written index
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        with caplog.at_level(logging.WARNING):
            client._write()

        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_converts_float_to_int(self, mock_socket_class):
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 5),
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {5: 21.0}

        client._write()

        mock_sock.sendall.assert_called_once()

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_clears_queue_when_the_ack_times_out(self, mock_socket_class):
        """A write that fails must not stay queued.

        Nothing retries `client.write()` - the coordinator raises to the
        caller and the entity re-syncs to the device value - so an entry left
        behind is never a pending retry, only a delayed replay.
        """
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            TimeoutError("timed out"),
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42}

        with pytest.raises(TimeoutError):
            client._write()

        assert client.parameters.queue == {}

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_failed_write_is_not_replayed_by_the_next_write(self, mock_socket_class):
        """A parameter whose write failed must not ride along on a later,
        unrelated write - the user was already told it was reverted."""
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [TimeoutError("timed out")]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {2: 500}  # DHW target, write times out

        with pytest.raises(TimeoutError):
            client._write()

        # Later, an unrelated parameter is written over a healthy socket.
        # `parameters.set` mutates the existing queue dict rather than
        # replacing it, so a stale entry would still be in there.
        mock_sock.reset_mock()
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 2),
            struct.pack(">i", 3002),
            struct.pack(">i", 108),
        ]
        client.parameters.queue[108] = 1

        client._write()

        written = [
            struct.unpack(">iii", call.args[0])[1]
            for call in mock_sock.sendall.call_args_list
        ]
        assert written == [108]

    def test_parameters_set_mutates_the_queue_in_place(self):
        """Characterisation test pinning the pinned library's contract.

        `test_failed_write_is_not_replayed_by_the_next_write` reproduces the
        replay by mutating `queue` directly, which is only a faithful model of
        `Parameters.set` while `set` writes into the existing dict rather than
        rebinding it. If a future luxtronik release rebinds, that test would
        stop reproducing anything and still pass - this one fails loudly
        instead.
        """
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        queue = client.parameters.queue

        client.parameters.set(2, 50.0)  # ID_Einst_BWS_akt, Celsius -> tenths

        assert client.parameters.queue is queue
        assert queue == {2: 500}

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_write_clears_acked_entries_when_a_later_one_fails(self, mock_socket_class):
        """Partial batch failure (e.g. a multi-row timer schedule): entries the
        controller already acked must not be written a second time."""
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = [
            struct.pack(">i", 3002),
            struct.pack(">i", 1),  # first parameter acked
            TimeoutError("timed out"),  # second never acks
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client.parameters.queue = {1: 42, 2: 43}

        with pytest.raises(TimeoutError):
            client._write()

        assert client.parameters.queue == {}


def _fragmented_recv(payload: bytes, chunk_sizes: list[int]):
    """Build a recv() side effect that serves ``payload`` in short reads.

    Mimics a real stream socket: never returns more than the requested number
    of bytes, but may return fewer - which is exactly what happens when a TCP
    segment boundary falls inside a value.
    """
    stream = bytearray(payload)
    sizes = list(chunk_sizes)

    def recv(size):
        take = min(size, sizes.pop(0) if sizes else size, len(stream))
        chunk = bytes(stream[:take])
        del stream[:take]
        return chunk

    return recv


def _calculations_response(
    flow_in: int = 225, outdoor: int = 133, operation_seconds: int = 91300187, stat=0
) -> list[bytes]:
    """Socket reads for one 3004 reply, in the controller's raw register units."""
    values = [0] * 270
    values[10] = flow_in
    values[15] = outdoor
    values[63] = operation_seconds
    return [
        struct.pack(">i", 3004),
        struct.pack(">i", stat),
        struct.pack(">i", len(values)),
        *(struct.pack(">i", value) for value in values),
    ]


def _parameters_response() -> list[bytes]:
    """Socket reads for one 3003 reply."""
    return [
        struct.pack(">i", 3003),
        struct.pack(">i", 2),
        struct.pack(">i", 0),
        struct.pack(">i", 5),
    ]


def _visibilities_response(first: int) -> list[bytes]:
    """Socket reads for one 3005 reply, whose items are single bytes."""
    return [
        struct.pack(">i", 3005),
        struct.pack(">i", 1),
        struct.pack(">b", first),
    ]


def _read_calculations(client: Luxtronik, retries: int) -> None:
    client._read_data(3004, 4, client.calculations, "calculations", retries=retries)


@patch("custom_components.luxtronik2.lux_helper.time.sleep")
@patch("custom_components.luxtronik2.lux_helper.socket.socket")
class TestZeroedCalculationsBlock:
    """A glitch read returns the calculations with the measurements at 0.

    Seen in the statistics of an MSW4-16 / V3.92.1 on 2025-10-05, 2026-07-28
    and 2026-10-07: temperatures, flow rates, targets and lifetime counters at
    0. Every total-increasing counter then gained its whole lifetime.
    """

    @staticmethod
    def _client(mock_socket_class, *responses: list[bytes]) -> Luxtronik:
        # As at setup, before the first read: parse() would otherwise add the
        # registers past the library's table to the dict all instances share.
        isolate_instance_data()
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_sock.recv.side_effect = [item for reply in responses for item in reply]
        mock_socket_class.return_value = mock_sock
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        return client

    def test_retry_replaces_a_zeroed_block(self, mock_socket_class, mock_sleep):
        client = self._client(
            mock_socket_class,
            _calculations_response(0, 0, 0),
            _calculations_response(),
        )

        _read_calculations(client, retries=1)

        assert client.calculations.get(10).value == 22.5
        assert client.calculations.get(15).value == 13.3
        assert client.calculations.get(63).value == 91300187

    def test_persistent_zeroed_block_keeps_the_last_good_values(
        self, mock_socket_class, mock_sleep
    ):
        client = self._client(
            mock_socket_class,
            _calculations_response(),
            _calculations_response(0, 0, 0),
            _calculations_response(0, 0, 0),
        )

        _read_calculations(client, retries=0)
        _read_calculations(client, retries=1)

        assert client.calculations.get(10).value == 22.5
        assert client.calculations.get(63).value == 91300187
        assert client.stale_blocks == {"calculations"}

    def test_all_attempts_failing_is_left_to_the_coordinator(
        self, mock_socket_class, mock_sleep, caplog
    ):
        """The block goes stale and the coordinator logs that once (#906).

        Logging every failed poll at error level as well is what the quality
        scale rule log-when-unavailable asks to avoid.
        """
        client = self._client(
            mock_socket_class,
            _calculations_response(),
            _calculations_response(0, 0, 0),
            _calculations_response(0, 0, 0),
        )
        _read_calculations(client, retries=0)

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxtronik2"):
            _read_calculations(client, retries=1)

        assert client.stale_blocks == {"calculations"}
        failed = [r for r in caplog.records if "attempts to read" in r.getMessage()]
        assert [r.levelno for r in failed] == [logging.DEBUG]

    @staticmethod
    def _discard_message(caplog) -> str:
        """The one warning, in the form a user's automation may match on."""
        records = [r for r in caplog.records if "Discarding" in r.getMessage()]
        assert len(records) == 1
        assert records[0].name == "custom_components.luxtronik2"
        assert records[0].levelname == "WARNING"
        message = records[0].getMessage()
        assert message.startswith("Discarding zeroed calculations block")
        return message

    def test_zeroed_block_warns_once_per_read_however_many_retries_fail(
        self, mock_socket_class, mock_sleep, caplog
    ):
        client = self._client(
            mock_socket_class,
            _calculations_response(0, 0, 0),
            _calculations_response(0, 0, 0),
            _calculations_response(0, 0, 0),
        )

        with caplog.at_level(logging.WARNING):
            _read_calculations(client, retries=2)

        self._discard_message(caplog)

    def test_poll_after_a_good_one_reports_it_and_reads_on(
        self, mock_socket_class, mock_sleep, caplog
    ):
        client = self._client(
            mock_socket_class,
            _parameters_response(),
            _calculations_response(stat=3),
            _visibilities_response(0),
            _parameters_response(),
            _calculations_response(0, 0, 0, stat=7),
            _calculations_response(stat=3),
            _visibilities_response(1),
        )

        client._read()
        with caplog.at_level(logging.WARNING):
            client._read()

        assert "last good stat=3" in self._discard_message(caplog)
        assert client.visibilities.get(0).value == 1

    def test_failed_retries_after_a_good_poll_keep_the_poll_successful(
        self, mock_socket_class, mock_sleep
    ):
        client = self._client(
            mock_socket_class,
            _parameters_response(),
            _calculations_response(),
            _visibilities_response(0),
            _parameters_response(),
            *[_calculations_response(0, 0, 0)] * 5,
            _visibilities_response(0),
        )

        client._read()
        client._read()

        assert client.calculations.get(10).value == 22.5

    @pytest.mark.parametrize(
        "failed_attempt",
        [
            pytest.param(_calculations_response(0, 0, 0), id="zeroed"),
            pytest.param([TimeoutError("no reply")], id="timeout"),
        ],
    )
    def test_first_poll_without_calculations_fails(
        self, mock_socket_class, mock_sleep, failed_attempt
    ):
        """No last good values exist, and setup must not build entities on none.

        DHW and firmware-gated entities are only added once, so an empty first
        poll would leave them missing until the next reload.
        """
        client = self._client(
            mock_socket_class,
            _parameters_response(),
            *[failed_attempt] * 5,
            _parameters_response(),
            _calculations_response(),
            _visibilities_response(0),
        )

        with pytest.raises(OSError, match="calculations"):
            client._read()
        client._read()

        assert client.calculations.get(10).value == 22.5

    def test_zeroed_block_reports_what_the_controller_sent(
        self, mock_socket_class, mock_sleep, caplog
    ):
        """With the zeros discarded, this warning is the only trace of an event."""
        partly_zeroed = _calculations_response(0, 0, 0, stat=7)
        partly_zeroed[3 + 81] = struct.pack(">i", 86)  # the firmware's "V"
        partly_zeroed[3 + 82] = struct.pack(">i", 51)
        client = self._client(
            mock_socket_class,
            _calculations_response(stat=3),
            partly_zeroed,
            _calculations_response(stat=3),
        )

        _read_calculations(client, retries=0)
        with caplog.at_level(logging.WARNING):
            _read_calculations(client, retries=1)

        message = self._discard_message(caplog)
        assert "cmd=3004" in message
        assert "stat=7" in message
        assert "last good stat=3" in message
        assert "2 of 270 non-zero: 81=86, 82=51" in message
        assert "no write by this client yet" in message

    def test_zeroed_block_lists_at_most_20_non_zero_registers(
        self, mock_socket_class, mock_sleep, caplog
    ):
        mostly_intact = _calculations_response(0, 0, 0)
        for index in range(100, 130):
            mostly_intact[3 + index] = struct.pack(">i", 1)
        client = self._client(
            mock_socket_class, mostly_intact, _calculations_response()
        )

        with caplog.at_level(logging.WARNING):
            _read_calculations(client, retries=1)

        message = self._discard_message(caplog)
        assert "30 of 270 non-zero" in message
        assert "119=1" in message
        assert "120=1" not in message

    def test_zeroed_block_reports_the_time_since_the_last_write(
        self, mock_socket_class, mock_sleep, caplog
    ):
        client = self._client(
            mock_socket_class,
            [struct.pack(">i", 3002), struct.pack(">i", 1)],
            _calculations_response(0, 0, 0),
            _calculations_response(),
        )
        client.parameters.queue = {1: 5}

        with (
            patch(
                "custom_components.luxtronik2.lux_helper.time.monotonic",
                side_effect=[1000.0, 1041.0],
            ),
            caplog.at_level(logging.WARNING),
        ):
            client._write()
            _read_calculations(client, retries=1)

        assert "41 s since this client's last write" in self._discard_message(caplog)

    def test_a_write_that_was_never_acknowledged_still_counts(
        self, mock_socket_class, mock_sleep, caplog
    ):
        """A controller that reboots on a write (#761) never acks it."""
        client = self._client(
            mock_socket_class,
            [TimeoutError("no ack")],
            _calculations_response(0, 0, 0),
            _calculations_response(),
        )
        client.parameters.queue = {1: 5}

        with (
            patch(
                "custom_components.luxtronik2.lux_helper.time.monotonic",
                side_effect=[1000.0, 1041.0],
            ),
            caplog.at_level(logging.WARNING),
        ):
            with pytest.raises(TimeoutError):
                client._write()
            _read_calculations(client, retries=1)

        assert "41 s since this client's last write" in self._discard_message(caplog)

    @pytest.mark.parametrize(
        ("flow_in", "outdoor", "operation_seconds"),
        [
            pytest.param(0, 0, 91300187, id="both-temperatures-exactly-0"),
            pytest.param(0, 133, 0, id="new-pump-flow-exactly-0"),
            pytest.param(225, 0, 0, id="new-pump-outdoor-exactly-0"),
            pytest.param(225, 133, 0, id="new-pump"),
        ],
    )
    def test_live_readings_of_0_are_accepted_without_a_retry(
        self, mock_socket_class, mock_sleep, flow_in, outdoor, operation_seconds
    ):
        client = self._client(
            mock_socket_class,
            _calculations_response(flow_in, outdoor, operation_seconds),
        )

        _read_calculations(client, retries=1)

        assert client.calculations.get(10).value == flow_in / 10
        assert client.calculations.get(15).value == outdoor / 10
        assert client.calculations.get(63).value == operation_seconds
        mock_sleep.assert_not_called()

    def test_parameters_with_0_at_the_same_indices_are_accepted(
        self, mock_socket_class, mock_sleep
    ):
        """The check reads calculation indices, which mean nothing here."""
        values = [0] * 270
        values[1] = 5
        client = self._client(
            mock_socket_class,
            [
                struct.pack(">i", 3003),
                struct.pack(">i", len(values)),
                *(struct.pack(">i", value) for value in values),
            ],
        )

        client._read_data(3003, 4, client.parameters, "parameters", retries=1)

        assert client.parameters.get(1).value == 0.5
        mock_sleep.assert_not_called()


class TestLuxtronikReadData:
    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_oversized_length(self, mock_socket_class):
        """Data with length > max_data_length should be skipped."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        mock_sock.recv.side_effect = [
            struct.pack(">i", LUXTRONIK_PARAMETERS_READ),
            struct.pack(">i", 99999),
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, 100)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "test",
            retries=0,
        )

        parser.parse.assert_not_called()
        assert client.stale_blocks == {"test"}

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_success_parameters(self, mock_socket_class):
        """Successfully reads parameter data."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        # cmd, length=2, then 2 int values
        mock_sock.recv.side_effect = [
            struct.pack(">i", LUXTRONIK_PARAMETERS_READ),  # cmd
            struct.pack(">i", 2),  # length
            struct.pack(">i", 100),  # item 1
            struct.pack(">i", 200),  # item 2
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=0,
        )

        parser.parse.assert_called_once_with([100, 200])
        assert client.stale_blocks == set()
        assert client._parameters_parsed

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_calculations_has_stat_field(self, mock_socket_class):
        """Calculations read includes extra stat field."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_CALCULATIONS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        mock_sock.recv.side_effect = [
            struct.pack(">i", LUXTRONIK_CALCULATIONS_READ),  # cmd
            struct.pack(">i", 0),  # stat (extra field for calculations)
            struct.pack(">i", 1),  # length
            struct.pack(">i", 42),  # item
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_CALCULATIONS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "calcs",
            retries=0,
        )

        parser.parse.assert_called_once_with([42])

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_visibilities_zero_length_disconnects(self, mock_socket_class):
        """Visibilities with length <= 0 forces disconnect."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_SOCKET_READ_SIZE_CHAR,
            LUXTRONIK_VISIBILITIES_READ,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        mock_sock.recv.side_effect = [
            struct.pack(">i", LUXTRONIK_VISIBILITIES_READ),  # cmd
            struct.pack(">i", 0),  # length = 0
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_VISIBILITIES_READ,
            LUXTRONIK_SOCKET_READ_SIZE_CHAR,
            parser,
            "vis",
            retries=0,
        )

        parser.parse.assert_not_called()
        assert client._socket is None  # disconnected
        assert client.stale_blocks == {"vis"}

    @patch("custom_components.luxtronik2.lux_helper.time.sleep")
    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_retry_on_timeout(self, mock_socket_class, mock_sleep):
        """Retries on TimeoutError."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        # First attempt times out, second succeeds
        call_count = 0

        def recv_side_effect(size):
            nonlocal call_count
            call_count += 1
            if call_count <= 1:
                raise TimeoutError("timeout")
            if call_count == 2:
                return struct.pack(">i", LUXTRONIK_PARAMETERS_READ)
            if call_count == 3:
                return struct.pack(">i", 1)
            return struct.pack(">i", 99)

        mock_sock.recv.side_effect = recv_side_effect

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=1,
        )

        parser.parse.assert_called_once_with([99])
        mock_sleep.assert_called_once_with(1)
        assert client.stale_blocks == set()  # a retry that works is fresh data

    @patch("custom_components.luxtronik2.lux_helper.time.sleep")
    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_raises_when_the_heat_pump_is_gone(
        self, mock_socket_class, mock_sleep, caplog
    ):
        """A read that times out and can't reconnect is an outage, not a blip.

        The heat pump vanished without closing the connection (power cut,
        network loss): the read times out, and the reconnect fails. Retrying
        that only stalls the poll and logs every attempt; keeping the last
        values would hide the outage for a poll. Raise, so the coordinator
        reports it once and the entities go unavailable.
        """
        import logging

        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        # A valid fd, so the socket looks open and the read is really tried:
        # with -1 it would count as closed and reconnect before reading.
        dead = MagicMock()
        dead.fileno.return_value = 5
        dead.recv.side_effect = TimeoutError("timed out")
        unreachable = MagicMock()
        unreachable.connect.side_effect = TimeoutError("timed out")
        mock_socket_class.return_value = unreachable

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = dead
        parser = MagicMock()

        with (
            caplog.at_level(logging.DEBUG, logger="custom_components.luxtronik2"),
            pytest.raises(OSError),
        ):
            client._read_data(
                LUXTRONIK_PARAMETERS_READ,
                LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
                parser,
                "parameters",
            )

        parser.parse.assert_not_called()
        dead.sendall.assert_called_once()  # the read was tried and timed out
        mock_sleep.assert_called_once_with(1)  # one retry
        unreachable.connect.assert_called_once()  # no retries against a dead host
        assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_unexpected_error_disconnects(self, mock_socket_class):
        """Unexpected errors disconnect and return."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock
        mock_sock.recv.side_effect = ValueError("unexpected")

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=0,
        )

        parser.parse.assert_not_called()
        assert client.stale_blocks == {"params"}

    def test_read_exact_without_socket_raises(self):
        """Reading without a connection is an error, not a silent empty read."""
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = None

        with pytest.raises(OSError, match="not connected"):
            client._read_exact(4)

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_short_reads_are_reassembled(self, mock_socket_class):
        """A TCP short read must not drop or misalign items (issue #723)."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        # The heatpump answers cmd, length=3 and three ints, but the stream is
        # fragmented mid-integer the way a real TCP segment boundary does it.
        payload = struct.pack(">i", LUXTRONIK_PARAMETERS_READ)
        payload += struct.pack(">i", 3)
        payload += struct.pack(">iii", 100, 200, 300)
        # Every value gets split across two recv() returns.
        mock_sock.recv.side_effect = _fragmented_recv(payload, [3, 1] * 10)

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=0,
        )

        parser.parse.assert_called_once_with([100, 200, 300])

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_reports_fragmentation_once_per_block(
        self, mock_socket_class, caplog
    ):
        """Fragmentation is summarised per block, not logged per item."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        payload = struct.pack(">i", LUXTRONIK_PARAMETERS_READ)
        payload += struct.pack(">i", 2)
        payload += struct.pack(">ii", 100, 200)
        # cmd and length arrive whole; both items are split in two.
        mock_sock.recv.side_effect = _fragmented_recv(payload, [4, 4, 3, 1, 3, 1])

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        with caplog.at_level("DEBUG"):
            client._read_data(
                LUXTRONIK_PARAMETERS_READ,
                LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
                parser,
                "params",
                retries=0,
            )

        parser.parse.assert_called_once_with([100, 200])
        assert client._short_reads == 2
        assert len([r for r in caplog.records if "fragmented" in r.message]) == 1

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_item_timeout_does_not_parse_shifted_data(
        self, mock_socket_class
    ):
        """A timeout mid-block must abort, never parse a short/shifted list."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        mock_sock.recv.side_effect = [
            struct.pack(">i", LUXTRONIK_PARAMETERS_READ),  # cmd
            struct.pack(">i", 3),  # length
            struct.pack(">i", 100),  # item 1
            TimeoutError("timeout"),  # item 2 never arrives
            struct.pack(">i", 300),  # item 3
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=0,
        )

        parser.parse.assert_not_called()

    @patch("custom_components.luxtronik2.lux_helper.time.sleep")
    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_retry_discards_partial_data(self, mock_socket_class, mock_sleep):
        """Items read before a failed attempt must not leak into the retry."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        mock_sock.recv.side_effect = [
            # Attempt 1: dies after the first item
            struct.pack(">i", LUXTRONIK_PARAMETERS_READ),
            struct.pack(">i", 2),
            struct.pack(">i", 111),
            TimeoutError("timeout"),
            # Attempt 2: full, correct answer
            struct.pack(">i", LUXTRONIK_PARAMETERS_READ),
            struct.pack(">i", 2),
            struct.pack(">i", 100),
            struct.pack(">i", 200),
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=1,
        )

        parser.parse.assert_called_once_with([100, 200])
        mock_sleep.assert_called_once_with(1)

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_peer_close_aborts(self, mock_socket_class):
        """An empty recv() means the peer closed - abort instead of spinning."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        mock_sock.recv.side_effect = [
            struct.pack(">i", LUXTRONIK_PARAMETERS_READ),
            struct.pack(">i", 2),
            struct.pack(">i", 100),
            b"",  # connection died
        ]

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_PARAMETERS_READ,
            LUXTRONIK_SOCKET_READ_SIZE_INTEGER,
            parser,
            "params",
            retries=0,
        )

        parser.parse.assert_not_called()

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_data_visibilities_short_read(self, mock_socket_class):
        """Single-byte visibility items also survive a fragmented header."""
        from custom_components.luxtronik2.lux_helper import (
            LUXTRONIK_SOCKET_READ_SIZE_CHAR,
            LUXTRONIK_VISIBILITIES_READ,
        )

        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        payload = struct.pack(">i", LUXTRONIK_VISIBILITIES_READ)
        payload += struct.pack(">i", 3)
        payload += struct.pack(">bbb", 1, 0, 1)
        mock_sock.recv.side_effect = _fragmented_recv(payload, [3, 1, 2] * 5)

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        parser = MagicMock()

        client._read_data(
            LUXTRONIK_VISIBILITIES_READ,
            LUXTRONIK_SOCKET_READ_SIZE_CHAR,
            parser,
            "vis",
            retries=0,
        )

        parser.parse.assert_called_once_with([1, 0, 1])

    @patch("custom_components.luxtronik2.lux_helper.socket.socket")
    def test_read_calls_all_three_groups(self, mock_socket_class):
        """_read calls _read_data for parameters, calculations, visibilities."""
        mock_sock = MagicMock()
        mock_sock.fileno.return_value = -1
        mock_socket_class.return_value = mock_sock

        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._socket = mock_sock
        client._last_good_stat = 0  # the mock parses nothing itself

        client._parameters_parsed = True

        with patch.object(client, "_read_data") as mock_read_data:
            client._read()
            assert mock_read_data.call_count == 3

    def test_read_without_parameters_yet_raises(self):
        """Setup must not decide entities and devices from empty settings.

        Like the calculations: with no last good values, a stale parameters
        block on the first poll is a failed poll, so setup retries.
        """
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._last_good_stat = 0

        with (
            patch.object(client, "_read_data"),
            pytest.raises(OSError, match="No parameters read"),
        ):
            client._read()

    def test_read_resets_stale_blocks_each_poll(self):
        """A block that was stale last poll is fresh once this poll reads it."""
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client._last_good_stat = 0  # the mock parses nothing itself
        client._parameters_parsed = True
        client.stale_blocks = {"calculations"}

        with patch.object(client, "_read_data"):
            client._read()

        assert client.stale_blocks == set()

    def test_read_data_does_not_reset_stale_blocks(self):
        """Only a whole read starts afresh: one block's read adds to the set."""
        client = Luxtronik("192.168.1.100", DEFAULT_PORT, 10.0, DEFAULT_MAX_DATA_LENGTH)
        client.stale_blocks = {"calculations"}
        client._socket = MagicMock()
        client._socket.fileno.return_value = 5
        client._socket.recv.side_effect = ValueError("unexpected")

        client._read_data(3003, 4, MagicMock(), "parameters", 0)

        assert client.stale_blocks == {"calculations", "parameters"}
