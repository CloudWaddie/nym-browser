import asyncio
import json
import os
import re
import secrets
import signal
import socket
import struct
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from mixnet import (
    DIRECTORY,
    GATEWAYS,
    alternative_exits,
    directory,
    gateway_info,
    pick_route,
    tls_context,
)

CLIENT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).with_name(
    "nym-browser-proxy.exe" if sys.platform == "win32" else "nym-browser-proxy"
)
ERRORS = {
    "invalid",
    "subscription",
    "devices",
    "settings",
    "bandwidth",
    "bandwidth_storage",
    "bandwidth_fetch",
    "bandwidth_timeout",
    "bandwidth_unavailable",
    "gateway",
    "tunnel",
    "no_pair",
    "no_alternative",
    "directory",
}


def report(**message):
    print(json.dumps(message), flush=True)


@contextmanager
def endpoint():
    if sys.platform == "win32":
        yield r"\\.\pipe\nym-" + secrets.token_hex(16)
    else:
        with TemporaryDirectory(prefix="nym-", dir="/tmp") as temp:
            yield Path(temp) / "socks"


def client_environment(path):
    env = {"NYM_BROWSER_SOCKET": str(path)}
    if sys.platform == "win32":
        env["SystemRoot"] = os.environ["SystemRoot"]
        home = Path(os.environ["LOCALAPPDATA"]) / "NymBrowser"
    elif sys.platform == "darwin":
        import pwd

        user = pwd.getpwuid(os.getuid())
        home = Path(user.pw_dir) / "Library/Application Support/NymBrowser"
    else:
        home = Path.home()
    env["HOME"] = str(home)
    return env


async def open_proxy(path):
    if sys.platform != "win32":
        return await asyncio.open_unix_connection(path)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    transport, protocol = await loop.create_pipe_connection(
        lambda: asyncio.StreamReaderProtocol(reader), path
    )
    return reader, asyncio.StreamWriter(transport, protocol, reader, loop)


def peer_pid(writer):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        handle = wintypes.HANDLE(writer.get_extra_info("pipe").fileno())
        pid = wintypes.ULONG()
        get_pid = ctypes.windll.kernel32.GetNamedPipeServerProcessId
        if not get_pid(handle, ctypes.byref(pid)):
            raise ConnectionError
        return pid.value
    sock = writer.get_extra_info("socket")
    if sys.platform == "darwin":
        SOL_LOCAL, LOCAL_PEERPID = 0, 0x002
        return sock.getsockopt(SOL_LOCAL, LOCAL_PEERPID)
    peer = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    return struct.unpack("3i", peer)[0]


async def probe(path, pid):
    try:
        reader, writer = await open_proxy(path)
    except FileNotFoundError:
        return False
    try:
        if peer_pid(writer) != pid:
            raise ConnectionError
        writer.write(b"\x05\x01\x00")
        if await reader.readexactly(2) != b"\x05\x00":
            raise ConnectionError
        writer.write(b"\x05\x01\x00\x03\x07nym.com\x01\xbb")
        reply = await reader.readexactly(4)
        if reply[:3] != b"\x05\x00\x00":
            raise ConnectionError
        length = {1: 4, 4: 16}.get(reply[3])
        if reply[3] == 3:
            length = (await reader.readexactly(1))[0]
        if not length:
            raise ConnectionError
        await reader.readexactly(length + 2)
        await writer.start_tls(tls_context(), server_hostname="nym.com")
        writer.write(b"HEAD / HTTP/1.1\r\nHost: nym.com\r\nConnection: close\r\n\r\n")
        if not (await reader.readline()).startswith(b"HTTP/"):
            raise ConnectionError
        return True
    finally:
        writer.close()


async def message(client):
    data = json.loads(await client.stdout.readline())
    if "error" in data:
        raise RuntimeError(data["error"])
    return data


async def establish(client, path, mode, options=None):
    if (await message(client)).get("authenticated") is not True:
        raise RuntimeError("invalid")
    report(authenticated=True)
    nodes = None
    if mode == "mixnet":
        try:
            gateways, nodes = await asyncio.gather(
                asyncio.to_thread(directory, GATEWAYS),
                asyncio.to_thread(directory, DIRECTORY),
            )
            nodes = [row["description"] for row in nodes["data"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError("directory") from exc
    else:
        try:
            gateways = await asyncio.to_thread(directory, GATEWAYS)
        except (OSError, ValueError):
            gateways = []
            report(progress="directory_missing")
    countries = {}
    eligible_exits = set()
    try:
        selected = pick_route(
            nodes, gateways, options, countries=countries, eligible_exits=eligible_exits
        )
    except IndexError as exc:
        report(countries=countries)
        if options and options.get("rotate_from"):
            raise RuntimeError("no_alternative") from exc
        raise RuntimeError("no_pair") from exc
    if selected:
        entry, provider, _ = selected
        report(progress="selected")
        try:
            client.stdin.write(f"{entry} {provider}\n".encode())
            await client.stdin.drain()
        except ConnectionError:
            await asyncio.wait_for(message(client), 1)
            raise
    else:
        report(progress="automatic")
    route = await message(client)
    if route.get("bandwidth") is True:
        report(progress="setup")
        route = await message(client)
    if not route["entry"] or not route["exit"] or route["entry"] == route["exit"]:
        raise ConnectionError
    if selected and (
        route["entry"] != entry or route["exit"] != provider.split("@")[-1]
    ):
        raise RuntimeError("no_pair")
    report(progress="verifying")
    async with asyncio.timeout(90 if mode == "mixnet" else 45):
        while not await probe(path, client.pid):
            if client.returncode is not None:
                raise ConnectionError
            await asyncio.sleep(0.05)
    return {
        "entry": gateway_info(gateways, route["entry"]),
        "exit": gateway_info(gateways, route["exit"]),
        "countries": countries,
        "canRotate": bool(alternative_exits(gateways, eligible_exits, route["exit"])),
    }


async def run(mode, control, custom=False):
    report(account=True)
    options = json.loads(await control.readline()) if custom else {}
    if not isinstance(options, dict):
        report(error="settings")
        return
    settings = options.copy()
    previous = settings.pop("rotate_from", None)
    if (
        "rotate_from" in options
        and (
            not isinstance(previous, str)
            or not re.fullmatch("[1-9A-HJ-NP-Za-km-z]{32,44}", previous)
        )
    ) or (
        mode == "fast"
        and any(
            key not in ("route.entry_country", "route.exit_country")
            or not isinstance(value, str)
            or not re.fullmatch("[A-Z]{2}", value)
            for key, value in settings.items()
        )
    ):
        report(error="settings")
        return
    code = await control.readline()
    if not code.endswith(b"\n") or len(code.split()) != 24:
        raise RuntimeError("invalid")
    with endpoint() as path:
        client = await asyncio.create_subprocess_exec(
            CLIENT,
            mode,
            *(["--select"] if mode == "fast" and options else []),
            env=client_environment(path),
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            if mode == "mixnet":
                client.stdin.write(
                    json.dumps(settings, allow_nan=False).encode() + b"\n"
                )
            client.stdin.write(code)
            await client.stdin.drain()
            del code
            timeout = 240
            for wait, period in (
                ("wait_for_gateway", "max_startup_gateway_waiting_period"),
                ("wait_for_initial_topology", "max_startup_network_waiting_period"),
            ):
                if options.get("client." + wait):
                    timeout += min(7200, int(options.get("topology." + period, 4200)))
            endpoints = await asyncio.wait_for(
                establish(client, path, mode, options), timeout
            )
            address = path if sys.platform == "win32" else path.as_uri()
            report(ready=address, endpoints=endpoints)
            await message(client)
            raise ConnectionError
        finally:
            if client.returncode is None:
                client.kill()
            await client.wait()


def read_windows_control(control):
    import _winapi
    import msvcrt

    fd = sys.stdin.fileno()
    try:
        available = _winapi.PeekNamedPipe(msvcrt.get_osfhandle(fd))[0]
        if not available:
            return True
        data = os.read(fd, min(available, 65536))
    except OSError:
        return False
    control.feed_data(data)
    return bool(data)


async def main(mode, custom):
    loop = asyncio.get_running_loop()
    control = asyncio.StreamReader()
    if sys.platform != "win32":
        await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(control), sys.stdin
        )
    task = asyncio.create_task(run(mode, control, custom))
    if sys.platform != "win32":
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        while not task.done():
            if control.at_eof() or (
                sys.platform == "win32" and not read_windows_control(control)
            ):
                task.cancel()
                break
            await asyncio.wait({task}, timeout=0.25)
        await task
    except asyncio.CancelledError:
        pass
    except RuntimeError as error:
        code = str(error)
        report(error=code if code in ERRORS else "unavailable")
    except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError):
        report(error="unavailable")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:-1] not in ([], ["--settings"]) or sys.argv[-1] not in (
        "mixnet",
        "fast",
    ):
        sys.exit(2)
    asyncio.run(main(sys.argv[-1], len(sys.argv) == 3))
