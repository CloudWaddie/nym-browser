import asyncio
import os
import ssl
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "network"))

import mixnet
import route


@asynccontextmanager
async def listener(callback):
    with route.endpoint() as path:
        if sys.platform == "win32":
            loop = asyncio.get_running_loop()
            (server,) = await loop.start_serving_pipe(
                lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader(), callback),
                path,
            )
            try:
                await asyncio.sleep(0)
                yield path
            finally:
                server.close()
        else:
            async with await asyncio.start_unix_server(callback, path):
                yield path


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

    def test_gateway_filters_do_not_override_directory_checks(self):
        nodes = [node("entry"), node("insecure", tls=False), node("exit", exit=True)]
        gateways = [
            dict(
                row,
                location={
                    "two_letter_iso_country_code": "SE"
                    if row["identity_key"] == "exit"
                    else "AU"
                },
            )
            for row in self.gateways
        ]
        options = {
            "route.entry_country": "AU",
            "route.exit_country": "SE",
            "route.entry_id": "entry",
            "route.exit_id": "exit",
        }
        self.assertEqual(
            mixnet.pick_route(nodes, gateways, options)[:2], ("entry", "key.key@exit")
        )
        for name, value in [
            ("route.entry_country", "SE"),
            ("route.exit_country", "AU"),
            ("route.entry_id", "insecure"),
            ("route.exit_id", "missing"),
        ]:
            with self.assertRaises(IndexError):
                mixnet.pick_route(nodes, gateways, {**options, name: value})

    def test_entry_pin_does_not_collide_with_random_exit(self):
        nodes = [node("entry", exit=True), node("exit", exit=True)]
        self.assertEqual(
            mixnet.pick_route(nodes, self.gateways, {"route.entry_id": "entry"})[:2],
            ("entry", "key.key@exit"),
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

        async with listener(impostor) as path:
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

        async with listener(reject) as path:
            with self.assertRaises(ConnectionError):
                await route.probe(path, os.getpid())

    async def test_socks_success_still_requires_tls(self):
        hello = asyncio.get_running_loop().create_future()

        async def cleartext(reader, writer):
            await reader.readexactly(3)
            writer.write(b"\x05\x00")
            await reader.readexactly(14)
            writer.write(b"\x05\x00\x00\x01" + bytes(6))
            hello.set_result(await reader.readexactly(1))
            writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
            await reader.read()
            writer.close()

        async with listener(cleartext) as path:
            with self.assertRaises(ssl.SSLError):
                await asyncio.wait_for(route.probe(path, os.getpid()), 5)
            self.assertEqual(hello.result(), b"\x16")

    async def test_stdin_only_login_and_control_eof_reaps_client(self):
        read, write = os.pipe()
        code = b"notaword " * 24 + b"\n"
        sent = asyncio.Event()
        client = Mock(returncode=None, wait=AsyncMock())
        client.stdin.drain = AsyncMock(side_effect=sent.set)
        client.stdout.readline = asyncio.Event().wait
        with (
            os.fdopen(read, "rb") as reader,
            os.fdopen(write, "wb") as writer,
            patch("route.sys.stdin", reader),
            patch("route.report") as report,
            patch("route.asyncio.create_subprocess_exec", return_value=client) as start,
        ):
            task = asyncio.create_task(route.main("mixnet", True))
            writer.write(b"{}\n" + code)
            writer.flush()
            await asyncio.wait_for(sent.wait(), 3)
            writer.close()
            await asyncio.wait_for(task, 3)
        report.assert_called_once_with(account=True)
        self.assertEqual(start.call_args.args, (route.CLIENT, "mixnet"))
        self.assertNotIn("notaword", str(start.call_args.kwargs))
        self.assertEqual(client.stdin.write.call_args_list, [call(b"{}\n"), call(code)])
        client.kill.assert_called_once_with()
        client.wait.assert_awaited_once_with()
        if sys.platform != "win32":
            path = Path(start.call_args.kwargs["env"]["NYM_BROWSER_SOCKET"])
            self.assertFalse(path.parent.exists())

    async def test_windows_ready_is_the_managed_pipe(self):
        control = asyncio.StreamReader()
        control.feed_data(b"notaword " * 24 + b"\n")
        client = Mock(returncode=None, wait=AsyncMock())
        client.stdin.drain = AsyncMock()
        client.stdout.readline = AsyncMock(return_value=b'{"error":"subscription"}')
        with (
            patch("route.sys.platform", "win32"),
            patch.dict(os.environ, LOCALAPPDATA="local", SystemRoot="system"),
            patch("route.subprocess.CREATE_NO_WINDOW", 0, create=True),
            patch("route.report") as report,
            patch("route.asyncio.create_subprocess_exec", return_value=client) as start,
            patch("route.establish", return_value={}) as establish,
            self.assertRaisesRegex(RuntimeError, "subscription"),
        ):
            await route.run("fast", control)
        env = start.call_args.kwargs["env"]
        self.assertEqual(env["HOME"], str(Path("local/NymBrowser")))
        path = env["NYM_BROWSER_SOCKET"]
        self.assertRegex(path, r"^\\\\\.\\pipe\\nym-[0-9a-f]{32}$")
        establish.assert_awaited_once_with(client, path, "fast", {})
        report.assert_called_with(ready=path, endpoints={})
        client.kill.assert_called_once()

    @unittest.skipIf(sys.platform == "win32", "uses the Unix user database")
    def test_macos_home_and_trusted_roots(self):
        certifi = Mock()
        certifi.where.return_value = "/bundle/cacert.pem"
        with (
            patch("route.sys.platform", "darwin"),
            patch.dict(sys.modules, certifi=certifi),
            patch.dict(os.environ, HOME="/ignored"),
            patch("pwd.getpwuid", return_value=Mock(pw_dir="/Users/demo")),
            patch("mixnet.ssl.create_default_context") as context,
        ):
            self.assertEqual(
                route.client_environment("endpoint")["HOME"],
                "/Users/demo/Library/Application Support/NymBrowser",
            )
            route.tls_context()
            context.assert_called_once_with(cafile="/bundle/cacert.pem")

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
