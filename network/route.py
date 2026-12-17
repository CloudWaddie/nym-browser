import asyncio
import json
import os
import signal
import ssl
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from fast import fast
from mixnet import DIRECTORY, GATEWAYS, directory, mixnet
from transport import relay


def report(**message):
    print(json.dumps(message), flush=True)


async def probe(path):
    reader, writer = await asyncio.open_unix_connection(path)
    try:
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


@asynccontextmanager
async def mix_proxy(folder, nodes, gateways):
    async with mixnet(folder, nodes, gateways) as (client, connect, endpoints):
        path = folder / "socks"

        async def forward(reader, writer):
            try:
                remote = await connect()
                await relay((reader, writer), remote)
            except OSError:
                pass
            finally:
                writer.close()

        async with await asyncio.start_unix_server(forward, path):
            yield path, client, endpoints


@asynccontextmanager
async def verified_route(mode, control):
    if mode == "fast":
        with TemporaryDirectory(prefix="nym-", dir="/tmp") as temp:
            async with fast(Path(temp), control, report) as route:
                await asyncio.wait_for(probe(route[0]), 30)
                yield route
        return

    described, gateways = await asyncio.gather(
        asyncio.to_thread(directory, DIRECTORY), asyncio.to_thread(directory, GATEWAYS)
    )
    nodes = [row["description"] for row in described["data"]]
    for _ in range(3):
        with TemporaryDirectory(prefix="nym-", dir="/tmp") as temp:
            async with AsyncExitStack() as stack:
                try:
                    route = await stack.enter_async_context(
                        mix_proxy(Path(temp), nodes, gateways)
                    )
                    await asyncio.wait_for(probe(route[0]), 25)
                except (OSError, EOFError):
                    continue
                yield route
                return
    raise RuntimeError("gateway")


async def run(mode, control):
    async with verified_route(mode, control) as (path, process, endpoints):
        report(ready=path.as_uri(), endpoints=endpoints)
        await process.wait()
        raise ConnectionError


async def main(mode):
    loop = asyncio.get_running_loop()
    control = asyncio.StreamReader()
    await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(control), sys.stdin
    )
    task = asyncio.create_task(run(mode, control))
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
    if sys.argv[1:] not in (["mixnet"], ["fast"]):
        sys.exit(2)
    asyncio.run(main(sys.argv[1]))
