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
    @staticmethod
    def fast_gateway(key, country, works=True):
        return {
            "identity_key": key,
            "location": {"two_letter_iso_country_code": country},
            "lewes_protocol_details": {"content": {"enabled": True}},
            "last_probe": {"outcome": {"wg": {"can_handshake": works}}},
        }

    def test_picker_only_offers_distinct_compatible_gateways(self):
        gateways = [
            self.fast_gateway("a", "NL"),
            self.fast_gateway("b", "CH"),
            self.fast_gateway("c", "US", False),
        ]
        countries = {}
        self.assertIsNone(mixnet.pick_route(None, gateways, countries=countries))
        self.assertEqual(countries, {"entry": ["CH", "NL"], "exit": ["CH", "NL"]})
        options = {"route.exit_country": "CH"}
        self.assertEqual(
            mixnet.pick_route(None, gateways, options, countries=countries)[:2],
            ("a", "b"),
        )
        self.assertEqual(countries, {"entry": ["NL"], "exit": ["CH", "NL"]})
        options["route.entry_country"] = "CH"
        with self.assertRaises(IndexError):
            mixnet.pick_route(None, gateways, options)
        gateways.append(self.fast_gateway("d", "CH"))
        self.assertEqual(
            set(mixnet.pick_route(None, gateways, options)[:2]), {"b", "d"}
        )

    def test_picker_respects_mixnet_roles_and_pins(self):
        gateways = [
            dict(g, location={"two_letter_iso_country_code": country})
            for g, country in zip(MixnetTests.gateways, ["NL", "CH", "GB", "AU"])
        ]
        nodes = [
            node("entry"),
            node("exit", exit=True),
            node("insecure", tls=False),
            node("only"),
        ]
        countries = {}
        options = {"route.entry_id": "entry", "route.entry_country": "GB"}
        with self.assertRaises(IndexError):
            mixnet.pick_route(nodes, gateways, options, countries=countries)
        self.assertEqual(countries, {"entry": ["NL"], "exit": []})

    def test_new_exit_excludes_old_gateway_and_shared_addresses(self):
        gateways = [
            dict(self.fast_gateway(key, country), ip_addresses=[address])
            for key, country, address in (
                ("entry", "NL", "192.0.2.1"),
                ("exit", "CH", "192.0.2.2"),
                ("alias", "CH", "192.0.2.2"),
                ("other", "CH", "192.0.2.3"),
                ("wrong", "US", "192.0.2.4"),
            )
        ]
        options = {
            "route.entry_country": "NL",
            "route.exit_country": "CH",
            "rotate_from": "exit",
        }
        eligible = set()
        self.assertEqual(
            mixnet.pick_route(None, gateways, options, eligible_exits=eligible)[:2],
            ("entry", "other"),
        )
        self.assertEqual(eligible, {"exit", "alias", "other"})
        with self.assertRaises(IndexError):
            mixnet.pick_route(None, gateways[:3], options)

    def test_rotation_keeps_mixnet_pins_and_fails_if_only_exit_is_pinned(self):
        nodes = [node("entry"), node("exit", exit=True), node("only", exit=True)]
        options = {"route.entry_id": "entry", "rotate_from": "exit"}
        self.assertEqual(
            mixnet.pick_route(nodes, MixnetTests.gateways, options)[:2],
            ("entry", "key.key@only"),
        )
        options["route.exit_id"] = "exit"
        with self.assertRaises(IndexError):
            mixnet.pick_route(nodes, MixnetTests.gateways, options)

    async def test_rotation_is_one_shot_and_not_an_sdk_setting(self):
        previous = "a" * 44
        for mode in ("mixnet", "fast"):
            with self.subTest(mode=mode):
                control = asyncio.StreamReader()
                code = b"fixture " * 24 + b"\n"
                control.feed_data(
                    b'{"rotate_from":"' + previous.encode() + b'"}\n' + code
                )
                client = Mock(returncode=None, wait=AsyncMock())
                client.stdin.drain = AsyncMock()
                with (
                    patch(
                        "route.asyncio.create_subprocess_exec", return_value=client
                    ) as start,
                    patch(
                        "route.establish", side_effect=RuntimeError("no_alternative")
                    ) as establish,
                    patch("route.report"),
                    self.assertRaisesRegex(RuntimeError, "no_alternative"),
                ):
                    await route.run(mode, control, True)
                self.assertEqual(
                    establish.await_args.args[-1], {"rotate_from": previous}
                )
                if mode == "mixnet":
                    self.assertEqual(
                        client.stdin.write.call_args_list, [call(b"{}\n"), call(code)]
                    )
                else:
                    self.assertEqual(
                        start.call_args.args, (route.CLIENT, "fast", "--select")
                    )
                    client.stdin.write.assert_called_once_with(code)
                client.kill.assert_called_once()

    async def test_selected_fast_pair_is_checked_before_browsing(self):
        gateways = [self.fast_gateway("a", "NL"), self.fast_gateway("b", "CH")]
        client = Mock(pid=27)
        client.stdin.drain = AsyncMock()
        options = {"route.exit_country": "CH"}
        with (
            patch("route.directory", return_value=gateways),
            patch("route.report"),
            patch("route.probe") as probe,
        ):
            client.stdout = asyncio.StreamReader()
            client.stdout.feed_data(
                b'{"authenticated":true}\n{"entry":"b","exit":"a"}\n'
                b'{"authenticated":true}\n{"entry":"a","exit":"b"}\n'
                b'{"authenticated":true}\n'
            )
            with self.assertRaisesRegex(RuntimeError, "no_pair"):
                await route.establish(client, "path", "fast", options)
            client.stdin.write.assert_called_once_with(b"a b\n")
            probe.assert_not_awaited()
            endpoints = await route.establish(client, "path", "fast", options)
            self.assertEqual(endpoints["exit"]["country"], "CH")
            self.assertEqual(endpoints["countries"]["entry"], ["NL"])
            with self.assertRaisesRegex(RuntimeError, "no_pair"):
                await route.establish(
                    client, "path", "fast", {"route.exit_country": "US"}
                )
            probe.assert_awaited_once_with("path", 27)

    async def test_failed_pair_write_preserves_queued_helper_error_only(self):
        for mode in ("mixnet", "fast"):
            with (
                self.subTest(mode=mode),
                patch("route.directory", return_value={"data": []}),
                patch("route.pick_route", return_value=("a", "b", None)),
                patch("route.report") as report,
                patch("route.probe") as probe,
            ):
                client = Mock(stdout=asyncio.StreamReader())
                client.stdin.drain = AsyncMock(side_effect=ConnectionResetError())
                replies = iter(
                    [b'{"error":"bandwidth"}\n', b'{"entry":"a","exit":"b"}\n']
                )

                def respond(data, client=client, replies=replies):
                    client.stdout.feed_data(next(replies))

                client.stdin.write.side_effect = respond
                client.stdout.feed_data(b'{"authenticated":true}\n')
                with self.assertRaisesRegex(RuntimeError, "bandwidth"):
                    await route.establish(client, "path", mode)
                client.stdout.feed_data(b'{"authenticated":true}\n')
                with self.assertRaises(ConnectionResetError):
                    await route.establish(client, "path", mode)
                self.assertEqual(client.stdin.drain.await_count, 2)
                probe.assert_not_awaited()
                self.assertEqual(
                    report.call_args_list,
                    [
                        call(authenticated=True),
                        call(progress="directory_loading"),
                        call(progress="directory_ready"),
                        call(progress="route_selecting"),
                        call(progress="selected"),
                    ]
                    * 2,
                )

    async def test_proxy_progress_is_live_while_directory_is_pending(self):
        for mode in ("mixnet", "fast"):
            release = asyncio.Event()
            waiting = asyncio.Event()

            async def directory(fetch, url, release=release):
                await release.wait()
                return {"data": []} if url == route.DIRECTORY else []

            def capture(waiting=waiting, **message):
                if message == {"progress": "bandwidth_waiting"}:
                    waiting.set()

            client = Mock(stdout=asyncio.StreamReader())
            client.stdout.feed_data(
                b'{"authenticated":true}\n'
                b'{"progress":"bandwidth_opening"}\n'
                b'{"progress":"bandwidth_waiting private 192.0.2.1"}\n'
                b'{"progress":"gateway_socket","gateway":"private"}\n'
                b'{"progress":{"location":"private"}}\n'
                b'{"progress":"bandwidth_waiting"}\n'
            )
            with (
                self.subTest(mode=mode),
                patch("route.asyncio.to_thread", side_effect=directory),
                patch("route.pick_route", return_value=None),
                patch("route.report", side_effect=capture) as report,
                patch("route.probe") as probe,
            ):
                task = asyncio.create_task(route.establish(client, "path", mode))
                await asyncio.wait_for(waiting.wait(), 1)
                self.assertEqual(
                    report.call_args_list,
                    [
                        call(authenticated=True),
                        call(progress="directory_loading"),
                        call(progress="bandwidth_opening"),
                        call(progress="bandwidth_waiting"),
                    ],
                )
                client.stdout.feed_data(b'{"error":"bandwidth_fetch"}\n')
                with self.assertRaisesRegex(RuntimeError, "bandwidth_fetch"):
                    await asyncio.wait_for(task, 1)
                self.assertFalse(release.is_set())
                probe.assert_not_awaited()

    async def test_proxy_failure_events_preserve_terminal_errors(self):
        for stage, error in [
            ("login_timeout", "unavailable"),
            ("topology_timeout", "gateway"),
            ("tunnel_exit_failed", "tunnel"),
        ]:
            client = AsyncMock()
            client.stdout.readline.side_effect = [
                f'{{"progress":"{stage}"}}'.encode(),
                f'{{"error":"{error}"}}'.encode(),
            ]
            with (
                patch("route.report") as report,
                self.assertRaisesRegex(RuntimeError, error),
            ):
                await route.message(client)
            report.assert_called_once_with(progress=stage)

    async def test_fast_helper_ready_does_not_skip_directory_or_probe(self):
        release = asyncio.Event()
        pending = asyncio.Event()

        async def directory(fetch, url):
            await release.wait()
            return []

        def capture(**message):
            if message == {"progress": "directory_pending"}:
                pending.set()

        client = Mock(stdout=asyncio.StreamReader(), pid=27)
        client.stdout.feed_data(b'{"authenticated":true}\n{"entry":"a","exit":"b"}\n')
        with (
            patch("route.asyncio.to_thread", side_effect=directory),
            patch("route.report", side_effect=capture),
            patch("route.probe") as probe,
        ):
            task = asyncio.create_task(route.establish(client, "path", "fast"))
            await asyncio.wait_for(pending.wait(), 1)
            self.assertFalse(task.done())
            probe.assert_not_awaited()
            release.set()
            await asyncio.wait_for(task, 1)
            probe.assert_awaited_once_with("path", 27)

    async def test_fast_rejects_invalid_or_mixnet_options_before_login(self):
        for line in (
            b'{"route.exit_country":"sweden"}',
            b'{"traffic.disable_mix_hops":true}',
        ):
            control = asyncio.StreamReader()
            control.feed_data(line + b"\n")
            with patch("route.report") as report:
                await route.run("fast", control, True)
                report.assert_called_with(error="settings")

    async def test_fast_country_protocol_keeps_ready_after_authentication(self):
        control = asyncio.StreamReader()
        code = b"fixture " * 24 + b"\n"
        control.feed_data(b'{"route.exit_country":"CH"}\n' + code)
        client = Mock(pid=27, returncode=None, wait=AsyncMock())
        client.stdout = asyncio.StreamReader()
        client.stdout.feed_data(b'{"authenticated":true}\n')
        client.stdin.drain = AsyncMock()

        def send_pair(data):
            if data == b"a b\n":
                client.stdout.feed_data(
                    b'{"bandwidth":true}\n'
                    b'{"entry":"a","exit":"b"}\n'
                    b'{"error":"subscription"}\n'
                )

        client.stdin.write.side_effect = send_pair
        gateways = [self.fast_gateway("a", "NL"), self.fast_gateway("b", "CH")]
        with (
            patch("route.asyncio.create_subprocess_exec", return_value=client) as start,
            patch("route.directory", return_value=gateways),
            patch("route.probe", return_value=True),
            patch("route.report") as report,
            self.assertRaisesRegex(RuntimeError, "subscription"),
        ):
            await route.run("fast", control, True)
        self.assertEqual(start.call_args.args, (route.CLIENT, "fast", "--select"))
        self.assertEqual(
            client.stdin.write.call_args_list, [call(code), call(b"a b\n")]
        )
        *events, ready = report.call_args_list
        self.assertEqual(
            events,
            [
                call(account=True),
                call(authenticated=True),
                call(progress="directory_loading"),
                call(progress="directory_ready"),
                call(progress="route_selecting"),
                call(progress="selected"),
                call(progress="setup"),
                call(progress="verifying"),
                call(progress="socks_opening"),
                call(progress="probe_passed"),
            ],
        )
        self.assertIn("ready", ready.kwargs)
        self.assertEqual(ready.kwargs["endpoints"]["countries"]["entry"], ["NL"])

    async def test_supervisor_never_reports_raw_error_messages(self):
        for code, expected in [
            ("bandwidth_fetch", "bandwidth_fetch"),
            ("bandwidth_storage", "bandwidth_storage"),
            ("bandwidth_timeout", "bandwidth_timeout"),
            ("bandwidth_unavailable", "bandwidth_unavailable"),
            ("bandwidth\nprivate /home/fixture 192.0.2.1", "unavailable"),
        ]:
            with (
                self.subTest(code=code),
                patch.object(
                    asyncio.get_running_loop(), "connect_read_pipe", AsyncMock()
                ),
                patch.object(asyncio.get_running_loop(), "add_signal_handler"),
                patch("route.run", side_effect=RuntimeError(code)),
                patch("route.read_windows_control", return_value=True),
                patch("route.report") as report,
            ):
                await route.main("mixnet", False)
                report.assert_called_once_with(error=expected)

    async def test_only_managed_listener_is_accepted(self):
        received = asyncio.get_running_loop().create_future()

        async def impostor(reader, writer):
            received.set_result(await reader.read())
            writer.close()

        async with listener(impostor) as path:
            with patch("route.report") as report, self.assertRaises(ConnectionError):
                await route.probe(path, os.getpid() + 1)
            report.assert_called_with(progress="socks_peer_failed")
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
            with patch("route.report") as report, self.assertRaises(ConnectionError):
                await route.probe(path, os.getpid())
            report.assert_called_with(progress="socks_negotiation_failed")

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
            with patch("route.report") as report, self.assertRaises(ssl.SSLError):
                await asyncio.wait_for(route.probe(path, os.getpid()), 5)
            report.assert_called_with(progress="tls_failed")
            self.assertEqual(hello.result(), b"\x16")

    async def test_probe_retries_only_missing_socket_and_checks_http(self):
        for reply, final in [
            (b"HTTP/1.1 200 OK", "probe_passed"),
            (b"private", "http_failed"),
        ]:
            client = Mock(pid=17, returncode=None)
            client.stdout.readline = AsyncMock(
                side_effect=[b'{"authenticated":true}', b'{"entry":"a","exit":"b"}']
            )
            reader = asyncio.StreamReader()
            reader.feed_data(b"\x05\x00\x05\x00\x00\x01" + bytes(6) + reply + b"\r\n")
            writer = Mock(start_tls=AsyncMock())
            with (
                self.subTest(final=final),
                patch("route.directory", return_value=[]),
                patch(
                    "route.open_proxy",
                    side_effect=[
                        FileNotFoundError(),
                        FileNotFoundError(),
                        (reader, writer),
                    ],
                ),
                patch("route.peer_pid", return_value=17),
                patch("route.tls_context"),
                patch("route.report") as report,
            ):
                if final == "http_failed":
                    with self.assertRaises(ConnectionError):
                        await route.establish(client, "path", "fast")
                else:
                    await route.establish(client, "path", "fast")
            self.assertEqual(
                report.call_args_list[-8:],
                [
                    call(progress="socks_opening"),
                    call(progress="socks_retry"),
                    call(progress="socks_peer"),
                    call(progress="socks_negotiating"),
                    call(progress="socks_connecting"),
                    call(progress="tls_handshake"),
                    call(progress="http_check"),
                    call(progress=final),
                ],
            )
            writer.start_tls.assert_awaited_once()
            writer.close.assert_called_once()

    async def test_probe_timeout_does_not_signal_success_or_startup_timeout(self):
        client = Mock(pid=17, returncode=None, wait=AsyncMock())
        client.stdin.drain = AsyncMock()
        client.stdout.readline = AsyncMock(
            side_effect=[b'{"authenticated":true}', b'{"entry":"a","exit":"b"}']
        )
        control = asyncio.StreamReader()
        control.feed_data(b"fixture " * 24 + b"\n")
        timeout = asyncio.timeout
        with (
            patch("route.asyncio.create_subprocess_exec", return_value=client),
            patch("route.directory", return_value=[]),
            patch(
                "route.asyncio.timeout",
                side_effect=lambda s: timeout(0 if s == 45 else s),
            ),
            patch("route.open_proxy", side_effect=FileNotFoundError()),
            patch("route.report") as report,
            self.assertRaises(TimeoutError),
        ):
            await route.run("fast", control)
        report.assert_called_with(progress="probe_timeout")
        self.assertNotIn(call(progress="probe_passed"), report.call_args_list)
        client.kill.assert_called_once()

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
        client = Mock(pid=17, returncode=None, wait=AsyncMock())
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
        report.assert_called_with(ready=path, endpoints={}, proxy_pid=17)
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
