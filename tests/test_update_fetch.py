import asyncio
import os
import socket
import ssl
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "network"))

import route
import update_fetch

PIPE = r"\\.\pipe\nym-" + "a" * 32
SOCKS = b"\x05\x00\x05\x00\x00\x01" + bytes(6)
OK = b"HTTP/1.1 200 OK\r\n"
REDIRECT = b"HTTP/1.1 302 Found\r\nLocation: "
ASSET = b"https://release-assets.githubusercontent.com/blob?id=abc%2Fdef"


class FetchTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.target = Path(tmp) / "manifest-windows-x86_64.json"
        self.writers = []

    def fetch(self, *responses, limit=8, pids=None, socks=SOCKS):
        replies = iter(responses)

        async def connect(path):
            self.assertEqual(path, PIPE)
            reader = asyncio.StreamReader()
            reader.feed_data(socks)

            async def start_tls(context, server_hostname):
                self.assertIs(context, tls.return_value)
                reader.feed_data(next(replies))
                reader.feed_eof()

            writer = Mock(start_tls=AsyncMock(side_effect=start_tls), drain=AsyncMock())
            self.writers.append(writer)
            return reader, writer

        with (
            patch("update_fetch.sys.platform", "win32"),
            patch("update_fetch.open_proxy", connect),
            patch("update_fetch.peer_pid", side_effect=pids, return_value=17),
            patch("update_fetch.tls_context") as tls,
        ):
            update_fetch.fetch((PIPE, 17), self.target, limit)

    def test_rechecks_peer_before_sending_any_bytes_on_redirect(self):
        with self.assertRaises(ConnectionError):
            self.fetch(REDIRECT + ASSET + b"\r\n\r\n", pids=[17, 18])
        first, second = self.writers
        second.write.assert_not_called()
        second.start_tls.assert_not_called()
        first.transport.abort.assert_called_once()
        second.transport.abort.assert_called_once()
        self.assertFalse(self.target.exists())

    def test_socks_rejection_and_unsolicited_plaintext_fail_closed(self):
        for reply in (
            b"\x05\xff",
            b"\x05\x00\x05\x01\x00\x01",
            b"\x05\x00\x05\x00\x00\x03\x00",
            SOCKS + OK,
        ):
            with self.subTest(reply=reply), self.assertRaises(ConnectionError):
                self.fetch(socks=reply)
            self.writers[-1].start_tls.assert_not_called()

    def test_redirects_stay_on_github_release_hosts(self):
        for location in (
            b"",
            b"http://github.com/file",
            b"https://github.com/other/repo/releases/download/v1/file",
            b"https://github.com@localhost/file",
            b"https://release-assets.githubusercontent.com:8443/file",
            b"https://release-assets.githubusercontent.com.example.org/file",
            ASSET + b" HTTP/1.0",
            ASSET + b"\r\nLocation: " + ASSET,
        ):
            with self.subTest(location=location), self.assertRaises(ValueError):
                self.fetch(REDIRECT + location + b"\r\n\r\n")
        with self.assertRaisesRegex(ValueError, "Too many redirects"):
            self.fetch(*([REDIRECT + ASSET + b"\r\n\r\n"] * 6))

    def test_chunked_uses_cumulative_limit(self):
        response = (
            OK + b"Transfer-Encoding: Chunked\r\n\r\n3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n"
        )
        with self.assertRaisesRegex(ValueError, "Oversized"):
            self.fetch(response, limit=4)
        self.assertFalse(self.target.exists())
        self.fetch(response, limit=5)
        self.assertEqual(self.target.read_bytes(), b"abcde")

    def test_rejects_ambiguous_truncated_and_oversized_responses(self):
        chunked = OK + b"Transfer-Encoding: chunked\r\n"
        for response in (
            b"HTTP/1.1 206 Partial Content\r\nContent-Length: 1\r\n\r\nx",
            OK + b"X-Test: " + b"x" * 65536 + b"\r\nContent-Length: 1\r\n\r\nx",
            OK + b"Content-Length: 1\r\ncontent-length: 1\r\n\r\nx",
            OK + b"Content-Length: +1\r\n\r\nx",
            OK + b"Content-Length: 9\r\n\r\n",
            OK + b"Content-Length: 2\r\n\r\nx",
            OK + b"Content-Encoding: gzip\r\nContent-Length: 1\r\n\r\nx",
            OK + b"\r\nx",
            chunked + b"Content-Length: 1\r\n\r\n1\r\nx\r\n0\r\n\r\n",
            chunked + b"\r\nFFFFFFFF\r\n",
            chunked + b"\r\n1\r\nx??0\r\n\r\n",
            chunked + b"\r\n1\r\nx\r\n0\r\n",
        ):
            with (
                self.subTest(response=response[:85]),
                self.assertRaises((ValueError, EOFError)),
            ):
                self.fetch(response)
            self.assertFalse(self.target.exists())

    def test_timeout_cancels_connection_and_removes_partial_file(self):
        timeout = asyncio.timeout
        with (
            patch("update_fetch.asyncio.timeout", side_effect=lambda s: timeout(0)),
            self.assertRaises(TimeoutError),
        ):
            self.fetch(socks=b"")
        self.writers[-1].transport.abort.assert_called_once()
        self.assertFalse(self.target.exists())

    def test_only_managed_platform_endpoints_and_integer_pids(self):
        unix = "file:///tmp/nym-private/socks"
        with patch("update_fetch.sys.platform", "win32"):
            self.assertEqual(update_fetch._endpoint(PIPE, 17), PIPE)
            for path in (unix, PIPE + "x", PIPE.replace(r"\\.", r"\\remote")):
                with self.assertRaises(ValueError):
                    update_fetch._endpoint(path, 17)
            for pid in (None, 0, -1, True, "17", 2**32):
                with self.assertRaises(ValueError):
                    update_fetch._endpoint(PIPE, pid)
        with patch("update_fetch.sys.platform", "darwin"):
            for path in (
                PIPE,
                unix + "?x",
                "file:///tmp/nym-../socks",
                "localhost:9050",
            ):
                with self.assertRaises(ValueError):
                    update_fetch._endpoint(path, 17)

    @unittest.skipIf(sys.platform == "win32", "Unix endpoint permissions")
    def test_requires_private_directory_and_socket(self):
        with route.endpoint() as path:
            path.touch()
            with self.assertRaises(ValueError):
                update_fetch._endpoint(path.as_uri(), 17)
            path.unlink()
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(str(path))
                path.parent.chmod(0o755)
                with self.assertRaises(ValueError):
                    update_fetch._endpoint(path.as_uri(), 17)

    def test_invalid_parameters_and_existing_file_do_not_open_a_connection(self):
        with patch("update_fetch.open_proxy") as connect:
            for limit in (0, -1, True, 1024**3 + 1):
                with self.assertRaises(ValueError):
                    update_fetch.fetch((PIPE, 17), self.target, limit)
            with self.assertRaises(ValueError):
                update_fetch.fetch((PIPE, 17), self.target.with_name("bad?name"), 8)
            self.target.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                update_fetch.fetch((PIPE, 17), self.target, 8)
            self.assertEqual(self.target.read_bytes(), b"existing")
            connect.assert_not_awaited()


@unittest.skipUnless(
    sys.platform == "linux", "Unix socket with local OpenSSL 3 fixture"
)
class TunnelTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_tls_through_private_socks_with_remote_dns_on_each_hop(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        cert, key = tmp / "cert.pem", tmp / "key.pem"
        await asyncio.to_thread(
            subprocess.run,
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:P-256",
                "-nodes",
                "-keyout",
                key,
                "-out",
                cert,
                "-subj",
                "/CN=fixture",
                "-addext",
                "subjectAltName=DNS:github.com,DNS:release-assets.githubusercontent.com",
            ],
            stderr=subprocess.DEVNULL,
            check=True,
        )
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(cert, key)
        client = ssl.create_default_context(cafile=cert)
        target = tmp / "manifest-macos-aarch64.json"
        tagged = f"/CloudWaddie/nym-browser/releases/download/v2/{target.name}"
        body = b"x" * 140000
        responses = iter(
            [
                REDIRECT + f"https://github.com{tagged}\r\n\r\n".encode(),
                REDIRECT + ASSET + b"\r\n\r\n",
                OK + f"Content-Length: {len(body)}\r\n\r\n".encode() + body,
            ]
        )
        requests = []

        async def proxy(reader, writer):
            try:
                greeting = await reader.readexactly(3)
                writer.write(b"\x05\x00")
                connect = await reader.readexactly(5)
                address = await reader.readexactly(connect[-1] + 2)
                writer.write(SOCKS[2:])
                await writer.start_tls(server)
                request = await reader.readuntil(b"\r\n\r\n")
                requests.append((greeting, connect, address, request))
                writer.write(next(responses))
                await writer.drain()
            finally:
                writer.close()

        with (
            route.endpoint() as path,
            patch("update_fetch.tls_context", return_value=client),
            patch("socket.getaddrinfo", side_effect=AssertionError("local DNS")),
            patch("asyncio.open_connection", side_effect=AssertionError("direct TCP")),
        ):
            async with await asyncio.start_unix_server(proxy, path):
                await asyncio.to_thread(
                    update_fetch.fetch, (path.as_uri(), os.getpid()), target, len(body)
                )
        self.assertEqual(target.read_bytes(), body)
        expected = [
            (
                "github.com",
                f"/CloudWaddie/nym-browser/releases/latest/download/{target.name}",
            ),
            ("github.com", tagged),
            ("release-assets.githubusercontent.com", "/blob?id=abc%2Fdef"),
        ]
        for (host, path), (greeting, connect, address, request) in zip(
            expected, requests, strict=True
        ):
            self.assertEqual(greeting, b"\x05\x01\x00")
            self.assertEqual(connect, b"\x05\x01\x00\x03" + bytes([len(host)]))
            self.assertEqual(address, host.encode() + b"\x01\xbb")
            self.assertTrue(
                request.startswith(f"GET {path} HTTP/1.1\r\nHost: {host}\r\n".encode())
            )
