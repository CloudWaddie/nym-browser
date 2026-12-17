import tarfile
from pathlib import Path


def adapt(path, changes):
    text = path.read_text()
    for old, new in changes.items():
        if old not in text:
            raise ValueError(f"Upstream changed in {path}: {old!r}")
        text = text.replace(old, new)
    path.write_text(text)


def prepare(download, cache):
    cache = Path(cache)
    with tarfile.open(download("vpn")) as source:
        for member in source:
            _, _, path = member.name.partition("/")
            if path.startswith("nym-vpn-core/"):
                member.name = path
                source.extract(member, cache, filter="data")
    manifest = cache / "nym-vpn-core/Cargo.toml"
    text = (
        manifest.read_text()
        .replace(
            'git = "https://github.com/nymtech/nym", branch = "vpn/release/2026.24-kyoto"',
            'version = "=4.0.0"',
        )
        .replace(
            'git = "https://github.com/nymtech/nym-bridges", rev = "b6c34b84b2d8e95864c21ab03ace554b5e675e72"',
            'version = "=0.4.0"',
        )
    )
    manifest.write_text(text)
    adapt(
        manifest.parent / "crates/nym-vpn-lib-types/src/diagnostic.rs",
        {
            "value.psk.as_ref().map": "Some(&value.psk).map",
        },
    )
    for crate in ("socks", "relay"):
        with tarfile.open(download(crate)) as source:
            source.extractall(cache, filter="data")
    socks = cache / "nym-socks5-client-core-4.0.0/src/socks"
    adapt(
        socks / "server.rs",
        {
            "    listening_address: SocketAddr,\n": "",
            "            listening_address: bind_address,\n": "",
            "use tokio::net::TcpListener;": "use tokio::net::UnixListener;",
            "TcpListener::bind(self.listening_address)\n            .await": 'UnixListener::bind(std::env::var_os("NYM_BROWSER_SOCKET").expect("private socket"))',
            "{remote}": "{remote:?}",
        },
    )
    adapt(
        socks / "client.rs",
        {
            "TcpStream": "UnixStream",
            "use std::net::SocketAddr;": "use tokio::net::unix::SocketAddr;",
            "New connection from: {}": "New connection from: {:?}",
            "Authenticating w/ {}": "Authenticating w/ {:?}",
            ".ip()": ".as_pathname()",
            "peer_addr.to_string()": 'format!("{peer_addr:?}")',
        },
    )
    relay = cache / "nym-socks5-proxy-helpers-4.0.0/src/proxy_runner"
    adapt(relay / "mod.rs", {"TcpStream": "UnixStream"})
    for direction in ("inbound", "outbound"):
        adapt(relay / f"{direction}.rs", {"net::tcp::": "net::unix::"})
