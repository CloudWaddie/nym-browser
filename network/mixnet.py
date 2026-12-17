import asyncio
import json
import os
import secrets
import socket
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.request import urlopen

from transport import BIN, child

DIRECTORY = "https://validator.nymtech.net/api/v1/nym-nodes/described"
GATEWAYS = "https://nymvpn.com/api/public/v1/directory/gateways"
CLIENT = BIN / "nym-socks5-client"
HOST = "127.0.0.1"


def pick_route(nodes, gateways):
    probes = {
        item["identity_key"]: (item.get("last_probe") or {}).get("outcome", {})
        for item in gateways
    }

    def usable_exit(node):
        key = node["host_information"]["keys"]["ed25519"]
        result = probes.get(key, {}).get("socks5") or {}
        return result.get("can_proxy_https") and result.get("score") in (
            "medium",
            "high",
        )

    exits = [
        node
        for node in nodes
        if node["declared_role"]["exit_nr"]
        and (node.get("network_requester") or {}).get("uses_exit_policy")
        and usable_exit(node)
    ]
    exit_node = secrets.choice(exits)
    provider = exit_node["network_requester"]["address"]
    entries = [
        node["host_information"]["keys"]["ed25519"]
        for node in nodes
        if node["declared_role"]["entry"]
        and (node.get("mixnet_websockets") or {}).get("wss_port")
        and node["host_information"].get("hostname")
        and (
            probes.get(node["host_information"]["keys"]["ed25519"], {}).get("as_entry")
            or {}
        ).get("can_route")
        and node["host_information"]["keys"]["ed25519"]
        != exit_node["host_information"]["keys"]["ed25519"]
        and node["host_information"]["keys"]["ed25519"] != provider.split("@")[-1]
    ]
    return (
        secrets.choice(entries),
        provider,
        exit_node["auxiliary_details"].get("location"),
    )


def directory(url):
    with urlopen(url, timeout=12) as response:
        return json.load(response)


def gateway_info(gateways, identity):
    gateway = next((g for g in gateways if g["identity_key"] == identity), {})
    location = gateway.get("location") or {}
    return {
        "id": identity,
        "city": location.get("city"),
        "country": location.get("two_letter_iso_country_code"),
    }


def disable_stats(config):
    text = config.read_text()
    section = "[core.debug.stats_reporting]\nenabled = "
    text = text.replace(section + "true", section + "false")
    if tomllib.loads(text)["core"]["debug"]["stats_reporting"]["enabled"] is not False:
        raise ValueError("Unknown statistics configuration")
    config.write_text(text)


def owned_by(pid, port):
    target = f"0100007F:{port:04X}"
    with open(f"/proc/{pid}/net/tcp") as sockets:
        for line in sockets:
            fields = line.split()
            if fields[1] == target and fields[3] == "0A":
                inode = fields[9]
                break
        else:
            return False
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        try:
            if os.readlink(fd) == f"socket:[{inode}]":
                return True
        except FileNotFoundError:
            continue
    return False


@asynccontextmanager
async def mixnet(folder, nodes, gateways):
    env = dict(os.environ, HOME=str(folder))
    with socket.socket() as reservation:
        reservation.bind((HOST, 0))
        port = reservation.getsockname()[1]
        entry, provider, country = pick_route(nodes, gateways)
        client_id = "browser"
        args = ["--id", client_id, "--host", HOST, "--port", str(port)]
        async with child(
            CLIENT,
            "init",
            *args,
            "--force-tls-gateway",
            "--gateway",
            entry,
            "--provider",
            provider,
            env=env,
        ) as init:
            if await asyncio.wait_for(init.wait(), 18) != 0:
                raise ConnectionError

    disable_stats(folder / ".nym/socks5-clients" / client_id / "config/config.toml")
    async with child(CLIENT, "run", *args, env=env) as client:
        async with asyncio.timeout(30):
            while not owned_by(client.pid, port):
                if client.returncode is not None:
                    raise ConnectionError
                await asyncio.sleep(0.2)

        async def connect():
            reader, writer = await asyncio.open_connection(HOST, port)
            try:
                if client.returncode is not None or not owned_by(client.pid, port):
                    raise ConnectionError
            except Exception:
                writer.close()
                raise
            return reader, writer

        exit_info = gateway_info(gateways, provider.split("@")[-1])
        exit_info["country"] = exit_info["country"] or country
        yield (
            client,
            connect,
            {
                "entry": gateway_info(gateways, entry),
                "exit": exit_info,
            },
        )
