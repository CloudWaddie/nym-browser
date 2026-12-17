import asyncio
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mixnet import GATEWAYS, directory, gateway_info
from transport import BIN, PIPE, child, relay


@asynccontextmanager
async def fast(folder, control, report):
    if not os.access("/dev/net/tun", os.R_OK | os.W_OK):
        raise RuntimeError("tun")
    command = [
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        "--mount",
        "--pid",
        "--fork",
        "--kill-child",
        "--mount-proc",
        sys.executable,
        __file__,
        str(folder),
    ]
    async with child(*command, stdin=PIPE, stdout=PIPE) as worker:
        if await asyncio.wait_for(worker.stdout.readline(), 10) != b"isolated\n":
            raise RuntimeError("namespace")
        async with uplink(worker.pid):
            worker.stdin.write(b"start\n")
            while True:
                line = await asyncio.wait_for(worker.stdout.readline(), 120)
                if line == b"account\n":
                    report(account=True)
                    worker.stdin.write(await asyncio.wait_for(control.readline(), 180))
                elif line.startswith(b"ready "):
                    ids = json.loads(line[6:])
                    try:
                        gateways = await asyncio.to_thread(directory, GATEWAYS)
                    except (OSError, ValueError):
                        gateways = []
                    yield (
                        folder / "socks",
                        worker,
                        {
                            role: gateway_info(gateways, key)
                            for role, key in ids.items()
                        },
                    )
                    return
                elif line == b"invalid\n":
                    raise RuntimeError("invalid")
                else:
                    raise RuntimeError("tunnel")


@asynccontextmanager
async def uplink(pid):
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as reader, os.fdopen(write_fd, "wb") as writer:
        async with child(
            BIN / "slirp4netns",
            "--disable-host-loopback",
            "--configure",
            f"--ready-fd={write_fd}",
            str(pid),
            "tap0",
            pass_fds=(write_fd,),
        ):
            writer.close()
            if not await asyncio.wait_for(asyncio.to_thread(reader.read, 1), 10):
                raise RuntimeError("namespace")
            yield


def isolate():
    if os.getpid() != 1 or os.getuid() != 0 or socket.if_nameindex() != [(1, "lo")]:
        raise PermissionError
    certs = Path(ssl.get_default_verify_paths().cafile).read_bytes()
    for target in ("/run", "/etc"):
        subprocess.run(["mount", "-t", "tmpfs", "tmpfs", target], check=True)
    Path("/etc/resolv.conf").write_text("nameserver 10.0.2.3\n")
    Path("/etc/hosts").write_text("127.0.0.1 localhost\n")
    Path("/etc/passwd").write_text("root:x:0:0:root:/root:/bin/sh\n")
    Path("/etc/group").write_text("root:x:0:\n")
    Path("/etc/ssl/certs").mkdir(parents=True)
    Path("/etc/ssl/certs/ca-certificates.crt").write_bytes(certs)
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/certs/ca-certificates.crt"
    os.environ.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
    for name in ("DATA", "CONFIG", "LOG"):
        os.environ[f"NYM_VPND_{name}_DIR"] = str(Path.home() / "fast" / name.lower())


async def vpn(*args, data=None):
    async with child(
        BIN / "nym-vpnc", *args, stdin=PIPE, stdout=PIPE, stderr=PIPE
    ) as cli:
        out, err = await cli.communicate(data)
        if cli.returncode:
            if args == ("account", "get") and b"NoAccountStored" in err:
                return None
            raise ConnectionError
        return out


async def open_tunnel(ip, port, *, tls=None):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        # Linux NymVPN creates the entry TUN first and the exit TUN second.
        # Never let the namespace's bootstrap route carry browser traffic.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tun1\0")
        await asyncio.get_running_loop().sock_connect(
            sock, (str(ipaddress.IPv4Address(ip)), port)
        )
        return await asyncio.open_connection(
            sock=sock, ssl=bool(tls), server_hostname=tls
        )
    except BaseException:
        sock.close()
        raise


async def resolve(host):
    if not re.fullmatch(rb"[a-zA-Z0-9._-]{1,253}", host):
        raise ValueError
    reader, writer = await open_tunnel("1.1.1.1", 443, tls="cloudflare-dns.com")
    try:
        writer.write(
            b"GET /dns-query?type=A&name=" + host + b" HTTP/1.0\r\n"
            b"Host: cloudflare-dns.com\r\nAccept: application/dns-json\r\n\r\n"
        )
        await reader.readuntil(b"\r\n\r\n")
        response = json.loads(await reader.read())
        for answer in response.get("Answer", []):
            if answer["type"] == 1:
                return ipaddress.IPv4Address(answer["data"])
        raise ConnectionError
    finally:
        writer.close()


async def serve(reader, writer):
    try:
        async with asyncio.timeout(25):
            version, count = await reader.readexactly(2)
            if version != 5 or 0 not in await reader.readexactly(count):
                return
            writer.write(b"\x05\x00")
            request = await reader.readexactly(4)
            if request[:3] != b"\x05\x01\x00":
                return
            if request[3] == 3:
                size = (await reader.readexactly(1))[0]
                ip = await resolve(await reader.readexactly(size))
            elif request[3] == 1:
                ip = ipaddress.IPv4Address(await reader.readexactly(4))
            else:
                return
            if not ip.is_global or ip.is_multicast:
                return
            port = int.from_bytes(await reader.readexactly(2), "big")
            remote = await open_tunnel(ip, port)
            writer.write(b"\x05\x00\x00\x01" + bytes(6))
        await relay((reader, writer), remote)
    except (OSError, EOFError, ValueError):
        pass
    finally:
        writer.close()


def tunnel_gateways(status):
    match = re.match(
        rb"State: Connected wg to \S+ \[([A-Za-z0-9]+)\] \S+ \S+ \[([A-Za-z0-9]+)\]",
        status,
    )
    if not match:
        return None
    return {"entry": match[1].decode(), "exit": match[2].decode()}


async def worker(folder):
    isolate()
    print("isolated", flush=True)
    if sys.stdin.readline() != "start\n":
        return
    async with child(BIN / "nym-vpnd") as daemon:
        async with asyncio.timeout(35):
            while daemon.returncode is None:
                try:
                    account = await vpn("account", "get")
                    break
                except ConnectionError:
                    await asyncio.sleep(0.5)
            else:
                return
        if account is None or b"unset" in account:
            print("account", flush=True)
            phrase = sys.stdin.readline().strip()
            if not re.fullmatch(r"[a-z]+(?: [a-z]+){11,23}", phrase):
                print("invalid", flush=True)
                return
            result = await vpn(
                "start-session", data=f"account set '{phrase}'\nexit-session\n".encode()
            )
            del phrase
            if b"Account set" not in result:
                print("invalid", flush=True)
                return
        await vpn(
            "tunnel", "set", "--two-hop", "on", "--ipv6", "off", "--netstack", "off"
        )
        await vpn("connect", "--wait")
        gateways = tunnel_gateways(await vpn("status"))
        if not gateways:
            return
        socket.if_nametoindex("tun1")
        async with await asyncio.start_unix_server(serve, folder / "socks"):
            print("ready", json.dumps(gateways), flush=True)
            while True:
                await asyncio.sleep(2)
                if tunnel_gateways(await vpn("status")) != gateways:
                    return


if __name__ == "__main__":
    asyncio.run(worker(Path(sys.argv[1])))
