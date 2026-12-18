import json
import secrets
import ssl
import sys
from typing import NamedTuple
from urllib.request import urlopen

DIRECTORY = "https://validator.nymtech.net/api/v1/nym-nodes/described"
GATEWAYS = "https://nymvpn.com/api/public/v1/directory/gateways"


class Exit(NamedTuple):
    host: str
    gateway: str
    address: str
    location: str | None


def candidates(nodes, gateways):
    probes = {
        item["identity_key"]: (item.get("last_probe") or {}).get("outcome", {})
        for item in gateways
    }
    if nodes is None:
        keys = {
            item["identity_key"]
            for item in gateways
            if (item.get("lewes_protocol_details") or {})
            .get("content", {})
            .get("enabled")
            and (probes[item["identity_key"]].get("wg") or {}).get("can_handshake")
        }
        return keys, [Exit(key, key, key, None) for key in keys]

    entries, exits = set(), []
    for node in nodes:
        key = node["host_information"]["keys"]["ed25519"]
        probe = probes.get(key, {})
        if (
            node["declared_role"]["entry"]
            and (node.get("mixnet_websockets") or {}).get("wss_port")
            and node["host_information"].get("hostname")
            and (probe.get("as_entry") or {}).get("can_route")
        ):
            entries.add(key)
        result = probe.get("socks5") or {}
        if (
            node["declared_role"]["exit_nr"]
            and (node.get("network_requester") or {}).get("uses_exit_policy")
            and result.get("can_proxy_https")
            and result.get("score") in ("medium", "high")
        ):
            address = node["network_requester"]["address"]
            exits.append(
                Exit(
                    key,
                    address.split("@")[-1],
                    address,
                    node["auxiliary_details"].get("location"),
                )
            )
    return entries, exits


def alternative_exits(gateways, eligible, current):
    addresses = {
        item["identity_key"]: set(item.get("ip_addresses") or ()) for item in gateways
    }
    previous = addresses.get(current, set())
    return {
        key
        for key in eligible
        if key != current and previous.isdisjoint(addresses.get(key, ()))
    }


def pick_route(nodes, gateways, options=None, *, countries=None, eligible_exits=None):
    options = options or {}
    locations = {
        item["identity_key"]: (item.get("location") or {}).get(
            "two_letter_iso_country_code"
        )
        for item in gateways
    }
    entries, exits = candidates(nodes, gateways)
    if entry_id := options.get("route.entry_id"):
        entries &= {entry_id}
    if exit_id := options.get("route.exit_id"):
        exits = [item for item in exits if item.gateway == exit_id]
    selected_entries = entries
    selected_exits = exits
    if country := options.get("route.entry_country"):
        selected_entries = {k for k in entries if locations.get(k) == country}
    if country := options.get("route.exit_country"):
        selected_exits = [
            item for item in exits if locations.get(item.gateway) == country
        ]
    if countries is not None:
        available_entries = {
            locations[k]
            for k in entries
            if locations.get(k)
            and any(k not in (item.host, item.gateway) for item in selected_exits)
        }
        available_exits = {
            locations[item.gateway]
            for item in exits
            if locations.get(item.gateway)
            and not selected_entries.issubset({item.host, item.gateway})
        }
        countries.update(entry=sorted(available_entries), exit=sorted(available_exits))
    valid_exits = {
        item.gateway
        for item in selected_exits
        if not selected_entries.issubset({item.host, item.gateway})
    }
    if eligible_exits is not None:
        eligible_exits.update(valid_exits)
    if nodes is None and not options:
        return None
    if previous := options.get("rotate_from"):
        alternatives = alternative_exits(gateways, valid_exits, previous)
        selected_exits = [
            item for item in selected_exits if item.gateway in alternatives
        ]
    secrets.SystemRandom().shuffle(selected_exits)
    for item in selected_exits:
        eligible = selected_entries - {item.host, item.gateway}
        if eligible:
            return secrets.choice(tuple(eligible)), item.address, item.location
    raise IndexError("No eligible pair of gateways")


def tls_context():
    if sys.platform == "darwin":
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


def directory(url):
    with urlopen(url, timeout=12, context=tls_context()) as response:
        return json.load(response)


def gateway_info(gateways, identity):
    gateway = next((g for g in gateways if g["identity_key"] == identity), {})
    location = gateway.get("location") or {}
    return {
        "id": identity,
        "city": location.get("city"),
        "country": location.get("two_letter_iso_country_code"),
    }
