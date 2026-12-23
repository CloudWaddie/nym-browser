import asyncio
import os
import re
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit

from route import open_proxy, peer_pid, tls_context

RELEASES = "/CloudWaddie/nym-browser/releases"
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
MAX_REDIRECTS = 5


def _endpoint(uri, pid):
    if type(pid) is not int or not 0 < pid < 2**32:
        raise ValueError("Invalid proxy PID")
    if sys.platform == "win32":
        if not re.fullmatch(r"\\\\\.\\pipe\\nym-[0-9a-f]{32}", uri):
            raise ValueError("Invalid Nym pipe")
        return uri
    if not re.fullmatch(r"file:///tmp/nym-[a-zA-Z0-9_-]{1,64}/socks", uri):
        raise ValueError("Invalid Nym route")
    path = Path(uri.removeprefix("file://"))
    folder = path.parent.lstat()
    if (
        folder.st_uid != os.getuid()
        or folder.st_mode != stat.S_IFDIR | 0o700
        or not stat.S_ISSOCK(path.lstat().st_mode)
    ):
        raise ValueError("Not a private Nym socket")
    return path


async def _tunnel(reader, writer, pid, host):
    if peer_pid(writer) != pid:
        raise ConnectionError("Unverified Nym proxy")
    writer.write(b"\x05\x01\x00")
    if await reader.readexactly(2) != b"\x05\x00":
        raise ConnectionError("SOCKS negotiation failed")
    writer.write(
        b"\x05\x01\x00\x03" + bytes([len(host)]) + host.encode("ascii") + b"\x01\xbb"
    )
    reply = await reader.readexactly(4)
    if reply[:3] != b"\x05\x00\x00":
        raise ConnectionError("SOCKS connection failed")
    length = {1: 4, 4: 16}.get(reply[3])
    if reply[3] == 3:
        length = (await reader.readexactly(1))[0]
    if not length:
        raise ConnectionError("Invalid SOCKS address")
    await reader.readexactly(length + 2)
    if reader._buffer:
        raise ConnectionError("Unexpected plaintext before TLS")
    await writer.start_tls(tls_context(), server_hostname=host)


async def _headers(reader):
    try:
        data = await reader.readuntil(b"\r\n\r\n")
    except asyncio.LimitOverrunError as exc:
        raise ValueError("Oversized HTTP headers") from exc
    status, *lines = data[:-4].decode("ascii").split("\r\n")
    match = re.fullmatch(r"HTTP/1\.1 ([0-9]{3}) [ -~]*", status)
    if not match:
        raise ValueError("Invalid HTTP status")
    fields = {}
    for line in lines:
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[\t -~]*", line):
            raise ValueError("Invalid HTTP header")
        name, value = line.split(":", 1)
        name = name.lower()
        if name in (
            "content-length",
            "transfer-encoding",
            "content-encoding",
            "location",
        ):
            if name in fields:
                raise ValueError("Duplicate HTTP header")
            fields[name] = value.strip()
    return int(match[1]), fields


def _redirect(location, name):
    if not re.fullmatch(r"[!-~]+", location) or "\\" in location or "#" in location:
        raise ValueError("Invalid redirect")
    url = urlsplit(location)
    if url.scheme != "https" or not url.path.startswith("/"):
        raise ValueError("Not an HTTPS redirect")
    if url.netloc == "github.com":
        if not re.fullmatch(
            f"{RELEASES}/download/v[1-9][0-9]*/{re.escape(name)}", url.path
        ):
            raise ValueError("Wrong release asset")
    elif url.netloc not in ASSET_HOSTS:
        raise ValueError("Unexpected release host")
    return url.netloc, url.path + ("?" + url.query if url.query else "")


async def _copy(reader, output, size, limit):
    if size > limit:
        raise ValueError("Oversized update")
    while size:
        block = await reader.readexactly(min(size, 65536))
        output.write(block)
        size -= len(block)


async def _body(reader, fields, output, limit):
    if fields.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("Encoded update")
    length = fields.get("content-length")
    transfer = fields.get("transfer-encoding")
    if transfer is None:
        if not re.fullmatch("[0-9]{1,10}", length or ""):
            raise ValueError("Invalid content length")
        return await _copy(reader, output, int(length), limit)
    if transfer.lower() != "chunked" or length is not None:
        raise ValueError("Invalid transfer encoding")
    while True:
        line = await reader.readline()
        if not re.fullmatch(rb"[0-9a-fA-F]{1,8}\r\n", line):
            raise ValueError("Invalid chunk size")
        size = int(line, 16)
        await _copy(reader, output, size, limit)
        limit -= size
        if await reader.readexactly(2) != b"\r\n":
            raise ValueError("Invalid chunk terminator")
        if not size:
            return


async def _download(route, name, output, limit):
    uri, pid = route
    host, path = "github.com", f"{RELEASES}/latest/download/{name}"
    async with asyncio.timeout(3600 if limit > 4096 else 90):
        for _ in range(MAX_REDIRECTS + 1):
            async with asyncio.timeout(30):
                reader, writer = await open_proxy(_endpoint(uri, pid))
            try:
                async with asyncio.timeout(30):
                    await _tunnel(reader, writer, pid, host)
                    writer.write(
                        f"GET {path} HTTP/1.1\r\nHost: {host}\r\n"
                        "Accept-Encoding: identity\r\nConnection: close\r\n\r\n".encode(
                            "ascii"
                        )
                    )
                    await writer.drain()
                    status, fields = await _headers(reader)
                if status in (301, 302, 303, 307, 308):
                    host, path = _redirect(fields.get("location", ""), name)
                elif status == 200:
                    return await _body(reader, fields, output, limit)
                else:
                    raise ValueError("Release unavailable")
            finally:
                writer.transport.abort()
        raise ValueError("Too many redirects")


def fetch(route, target, limit):
    if type(limit) is not int or not 0 < limit <= 1024**3:
        raise ValueError("Invalid size limit")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", target.name):
        raise ValueError("Invalid asset name")
    output = target.open("xb")
    try:
        with output:
            asyncio.run(_download(route, target.name, output, limit))
    except BaseException:
        target.unlink(missing_ok=True)
        raise
