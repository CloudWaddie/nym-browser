import json
import secrets
import ssl
import sys
from urllib.request import urlopen

DIRECTORY = "https://validator.nymtech.net/api/v1/nym-nodes/described"
GATEWAYS = "https://nymvpn.com/api/public/v1/directory/gateways"


def pick_route(nodes, gateways, options=None):
    options = options or {}
    locations = {
        item["identity_key"]: (item.get("location") or {}).get(
            "two_letter_iso_country_code"
        )
        for item in gateways
    }

    def matches(role, key):
        identity = options.get(f"route.{role}_id")
        country = options.get(f"route.{role}_country")
        return (not identity or identity == key) and (
            not country or country == locations.get(key)
        )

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
        and matches("exit", node["network_requester"]["address"].split("@")[-1])
    ]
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
        and matches("entry", node["host_information"]["keys"]["ed25519"])
    ]
    secrets.SystemRandom().shuffle(exits)
    for exit_node in exits:
        provider = exit_node["network_requester"]["address"]
        excluded = {
            exit_node["host_information"]["keys"]["ed25519"],
            provider.split("@")[-1],
        }
        eligible = [key for key in entries if key not in excluded]
        if eligible:
            return (
                secrets.choice(eligible),
                provider,
                exit_node["auxiliary_details"].get("location"),
            )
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
