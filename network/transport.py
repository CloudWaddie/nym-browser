import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

BIN = Path(__file__).resolve().parent
NULL = asyncio.subprocess.DEVNULL
PIPE = asyncio.subprocess.PIPE


@asynccontextmanager
async def child(*args, stdin=NULL, stdout=NULL, stderr=NULL, **kwargs):
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=stdout, stdin=stdin, stderr=stderr, **kwargs
    )
    try:
        yield proc
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()
                await proc.wait()


async def relay(left, right):
    async def copy(reader, writer):
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()

    tasks = [
        asyncio.create_task(copy(left[0], right[1])),
        asyncio.create_task(copy(right[0], left[1])),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        left[1].close()
        right[1].close()
