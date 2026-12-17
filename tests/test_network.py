import asyncio
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "network"))

import fast
import mixnet
import route


def node(key, *, exit=False, tls=True):
    return {
        "host_information": {"keys": {"ed25519": key}, "hostname": "gateway.example"},
        "declared_role": {"entry": True, "exit_nr": exit},
        "network_requester": {"address": f"key.key@{key}", "uses_exit_policy": True},
        "mixnet_websockets": {"wss_port": 9001 if tls else None},
        "auxiliary_details": {"location": "AU"},
    }


class MixnetTests(unittest.TestCase):
    gateways = tuple(
        {
            "identity_key": key,
            "last_probe": {
                "outcome": {
                    "as_entry": {"can_route": True},
                    "socks5": {"can_proxy_https": True, "score": "high"},
                }
            },
        }
        for key in ("entry", "exit", "insecure", "only")
    )

    def test_distinct_entry_with_tls(self):
        nodes = [node("entry"), node("insecure", tls=False), node("exit", exit=True)]
        self.assertEqual(
            mixnet.pick_route(nodes, self.gateways), ("entry", "key.key@exit", "AU")
        )

    def test_route_labels_follow_gateway_identity(self):
        gateways = [
            {
                "identity_key": key,
                "location": {"city": city, "two_letter_iso_country_code": "AU"},
            }
            for key, city in [("exit", "Perth"), ("entry", "Sydney")]
        ]
        self.assertEqual(
            mixnet.gateway_info(gateways, "entry"),
            {"id": "entry", "city": "Sydney", "country": "AU"},
        )
        self.assertIsNone(mixnet.gateway_info(gateways, "missing")["country"])

    def test_fast_route_from_live_status_format(self):
        status = "State: Connected wg to 192.0.2.2:123 [EntryKey] → 192.0.2.3:456 [ExitKey] via bridge 192.0.2.4:443\n"
        self.assertEqual(
            fast.tunnel_gateways(status.encode()),
            {"entry": "EntryKey", "exit": "ExitKey"},
        )
        for invalid in (
            "State: Disconnected",
            status.replace("Connected", "Connecting"),
            status.replace("wg", "mix"),
        ):
            self.assertIsNone(fast.tunnel_gateways(invalid.encode()))

    def test_no_single_gateway_fallback(self):
        with self.assertRaises(IndexError):
            mixnet.pick_route([node("only", exit=True)], self.gateways)

    def test_unprobed_exit_is_not_used(self):
        with self.assertRaises(IndexError):
            mixnet.pick_route(
                [node("entry"), node("unprobed", exit=True)], self.gateways
            )

    def test_only_managed_listener_is_accepted(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            self.assertFalse(mixnet.owned_by(os.getpid(), port))
            listener.listen()
            self.assertTrue(mixnet.owned_by(os.getpid(), port))
            with patch("mixnet.os.readlink", return_value="socket:[0]"):
                self.assertFalse(mixnet.owned_by(os.getpid(), port))

    def test_client_stats(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "config.toml"
            config.write_text(
                "[core.debug.stats_reporting]\nenabled = true\n[other]\nenabled = true\n"
            )
            mixnet.disable_stats(config)
            self.assertEqual(
                config.read_text(),
                "[core.debug.stats_reporting]\nenabled = false\n[other]\nenabled = true\n",
            )


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_socks_handshake_never_verifies(self):
        async def reject(reader, writer):
            await reader.readexactly(3)
            writer.write(b"\x05\xff")
            writer.close()

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "socks"
            async with await asyncio.start_unix_server(reject, path):
                with self.assertRaises(ConnectionError):
                    await route.probe(path)

    async def test_fast_never_opens_an_unbound_socket(self):
        with (
            patch("fast.socket.socket") as make_socket,
            patch("fast.asyncio.open_connection") as connect,
        ):
            make_socket.return_value.setsockopt.side_effect = OSError("No exit")
            with self.assertRaises(OSError):
                await fast.open_tunnel("1.1.1.1", 443)
            make_socket.return_value.setsockopt.assert_called_once_with(
                socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tun1\0"
            )
            connect.assert_not_called()

    async def test_fast_denies_loopback_and_non_connect_commands(self):
        for request in (
            b"\x05\x01\x00\x01\x7f\x00\x00\x01\x01\xbb",
            b"\x05\x03\x00\x01",
        ):
            reader = asyncio.StreamReader()
            reader.feed_data(b"\x05\x01\x00" + request)
            reader.feed_eof()
            with (
                patch("fast.open_tunnel") as connect,
                patch("fast.socket.socket") as writer,
            ):
                await fast.serve(reader, writer)
                connect.assert_not_called()
                writer.close.assert_called_once()

    async def test_fast_requires_tun_before_starting(self):
        with patch("fast.os.access", return_value=False), patch("fast.child") as start:
            with self.assertRaisesRegex(RuntimeError, "tun"):
                async with fast.fast(Path("/tmp"), None, None):
                    self.fail("Fast started without TUN")
            start.assert_not_called()

    async def test_invalid_dns_name_is_not_forwarded(self):
        with patch("fast.open_tunnel", new_callable=AsyncMock) as connect:
            with self.assertRaises(ValueError):
                await fast.resolve(b"name\r\nHeader: value")
            connect.assert_not_called()
