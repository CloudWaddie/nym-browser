import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "network"))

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

    def test_no_single_gateway_fallback(self):
        with self.assertRaises(IndexError):
            mixnet.pick_route([node("only", exit=True)], self.gateways)

    def test_unprobed_exit_is_not_used(self):
        with self.assertRaises(IndexError):
            mixnet.pick_route(
                [node("entry"), node("unprobed", exit=True)], self.gateways
            )


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_managed_listener_is_accepted(self):
        received = asyncio.get_running_loop().create_future()

        async def impostor(reader, writer):
            received.set_result(await reader.read())
            writer.close()

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "socks"
            async with await asyncio.start_unix_server(impostor, path):
                with self.assertRaises(ConnectionError):
                    await route.probe(path, os.getpid() + 1)
                self.assertEqual(await asyncio.wait_for(received, 1), b"")

    async def test_fast_route_from_live_status_format(self):
        client = AsyncMock(pid=17)
        client.stdout.readline.side_effect = [
            b'{"authenticated":true}',
            b'{"entry":"EntryKey","exit":"ExitKey"}',
        ]
        path = Path("/tmp/unconnected")
        with (
            patch("route.report"),
            patch("route.directory", return_value=[]),
            patch("route.probe") as probe,
            patch.object(Path, "is_socket", return_value=True),
        ):
            endpoints = await route.establish(client, path, "fast")
            self.assertEqual(endpoints["entry"]["id"], "EntryKey")
            self.assertEqual(endpoints["exit"]["id"], "ExitKey")
            probe.assert_awaited_once_with(path, 17)
            for invalid in [
                b'{"error":"tunnel"}',
                b'{"entry":"same","exit":"same"}',
                b"{}",
            ]:
                client.stdout.readline.side_effect = [
                    b'{"authenticated":true}',
                    invalid,
                ]
                with self.assertRaises((ConnectionError, RuntimeError, KeyError)):
                    await route.establish(client, path, "fast")
            probe.assert_awaited_once()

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
        client = AsyncMock()
        client.stdout.readline.side_effect = [
            b'{"authenticated":true}',
            b'{"error":"tunnel"}',
        ]
        with (
            patch("route.report"),
            patch("route.directory", return_value=[]),
            patch("route.asyncio.open_connection") as connect,
            patch("route.probe") as probe,
        ):
            with self.assertRaisesRegex(RuntimeError, "tunnel"):
                await route.establish(client, Path("/tmp/unconnected"), "fast")
            connect.assert_not_called()
            probe.assert_not_called()

    async def test_login_precedes_directory_and_gateway_access(self):
        for mode in ("fast", "mixnet"):
            client = AsyncMock()
            client.stdout.readline.return_value = b'{"error":"subscription"}'
            with patch("route.directory") as directory, patch("route.probe") as probe:
                with self.assertRaisesRegex(RuntimeError, "subscription"):
                    await route.establish(client, Path("/tmp/unconnected"), mode)
                directory.assert_not_called()
                probe.assert_not_called()
