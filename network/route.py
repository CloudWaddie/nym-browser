import asyncio
import json
import os
import signal
import socket
import ssl
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from mixnet import DIRECTORY, GATEWAYS, directory, gateway_info, pick_route

CLIENT = Path(__file__).with_name("nym-browser-proxy")


def report(**message):
    print(json.dumps(message), flush=True)


async def probe(path, pid=None):
    reader, writer = await asyncio.open_unix_connection(path)
    try:
        peer = writer.get_extra_info("socket").getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, 12
        )
        if pid is not None and struct.unpack("3i", peer)[0] != pid:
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
        await writer.start_tls(ssl.create_default_context(), server_hostname="nym.com")
        writer.write(b"HEAD / HTTP/1.1\r\nHost: nym.com\r\nConnection: close\r\n\r\n")
        if not (await reader.readline()).startswith(b"HTTP/"):
            raise ConnectionError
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
    if mode == "mixnet":
        gateways, nodes = await asyncio.gather(
            asyncio.to_thread(directory, GATEWAYS),
            asyncio.to_thread(directory, DIRECTORY),
        )
        try:
            entry, provider, _ = pick_route(
                [row["description"] for row in nodes["data"]], gateways, options
            )
        except IndexError as exc:
            raise RuntimeError("no_pair") from exc
        client.stdin.write(f"{entry} {provider}\n".encode())
        await client.stdin.drain()
    else:
        try:
            gateways = await asyncio.to_thread(directory, GATEWAYS)
        except (OSError, ValueError):
            gateways = []
    route = await message(client)
    if not route["entry"] or not route["exit"] or route["entry"] == route["exit"]:
        raise ConnectionError
    async with asyncio.timeout(90 if mode == "mixnet" else 45):
        while not path.is_socket():
            if client.returncode is not None:
                raise ConnectionError
            await asyncio.sleep(0.05)
        await probe(path, client.pid)
    return {role: gateway_info(gateways, route[role]) for role in ("entry", "exit")}


async def run(mode, control, custom=False):
    report(account=True)
    options = json.loads(await control.readline()) if custom else {}
    if not isinstance(options, dict):
        report(error="settings")
        return
    code = await control.readline()
    if not code.endswith(b"\n") or len(code.split()) != 24:
        raise RuntimeError("invalid")
    with TemporaryDirectory(prefix="nym-", dir="/tmp") as temp:
        path = Path(temp) / "socks"
        client = await asyncio.create_subprocess_exec(
            CLIENT,
            mode,
            env={"HOME": str(Path.home()), "NYM_BROWSER_SOCKET": str(path)},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            if mode == "mixnet":
                client.stdin.write(
                    json.dumps(options, allow_nan=False).encode() + b"\n"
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
            report(ready=path.as_uri(), endpoints=endpoints)
            await message(client)
            raise ConnectionError
        finally:
            if client.returncode is None:
                client.kill()
            await client.wait()


async def main(mode, custom):
    loop = asyncio.get_running_loop()
    control = asyncio.StreamReader()
    await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(control), sys.stdin
    )
    task = asyncio.create_task(run(mode, control, custom))
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        while not task.done():
            if control.at_eof():
                task.cancel()
                break
            await asyncio.wait({task}, timeout=0.25)
        await task
    except asyncio.CancelledError:
        pass
    except RuntimeError as error:
        report(error=str(error))
    except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError):
        report(error="unavailable")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] not in (["mixnet"], ["fast"], ["--settings", "mixnet"]):
        sys.exit(2)
    asyncio.run(main(sys.argv[-1], len(sys.argv) == 3))
