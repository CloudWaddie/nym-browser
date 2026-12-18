import tarfile
from pathlib import Path


def adapt(path, changes):
    text = path.read_text(encoding="utf-8")
    for old, new in changes.items():
        if old not in text:
            raise ValueError(f"Upstream changed in {path}: {old!r}")
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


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
        manifest.read_text(encoding="utf-8")
        .replace(
            'git = "https://github.com/nymtech/nym", branch = "vpn/release/2026.24-kyoto"',
            'version = "=4.0.0"',
        )
        .replace(
            'git = "https://github.com/nymtech/nym-bridges", rev = "b6c34b84b2d8e95864c21ab03ace554b5e675e72"',
            'version = "=0.4.0"',
        )
    )
    manifest.write_text(text, encoding="utf-8")
    adapt(
        manifest.parent / "crates/nym-vpn-lib-types/src/diagnostic.rs",
        {
            "value.psk.as_ref().map": "Some(&value.psk).map",
        },
    )
    for crate in ("socks", "relay", "sqlx-macros", "smoltcp"):
        with tarfile.open(download(crate)) as source:
            source.extractall(cache, filter="data")
    adapt(
        cache / "sqlx-macros-core-0.9.1/src/query/mod.rs",
        {
            "database_url_parsed: database_url.parse()?,": (
                'database_url_parsed: database_url.replacen("sqlite://", "sqlite:", 1).parse()?,'
            ),
        },
    )
    adapt(
        cache / "smoltcp-0.13.1/Cargo.toml",
        {'    "phy-raw_socket",\n    "phy-tuntap_interface",\n': ""},
    )
    socks = cache / "nym-socks5-client-core-4.0.0/src/socks"
    relay = cache / "nym-socks5-proxy-helpers-4.0.0/src/proxy_runner"
    for module in (socks, relay):
        adapt(
            module.parents[1] / "Cargo.toml",
            {
                "[dependencies.tokio]": '[dependencies.nym-browser-ipc]\npath = "../../proxy/ipc"\n\n[dependencies.tokio]',
            },
        )
    adapt(
        socks / "server.rs",
        {
            "    listening_address: SocketAddr,\n": "",
            "            listening_address: bind_address,\n": "",
            "use tokio::net::TcpListener;": "use nym_browser_ipc::Listener;",
            "let listener = TcpListener::bind(self.listening_address)\n            .await": (
                "let _listener_guard = self.shutdown.clone_shutdown_token().drop_guard();\n"
                '        let mut listener = Listener::bind(std::env::var_os("NYM_BROWSER_SOCKET").expect("private socket"))'
            ),
            "Ok((stream, remote)) = listener.accept() => {": "accepted = listener.accept() => {\n                    let (stream, remote) = accepted?;",
            "{remote}": "{remote:?}",
        },
    )
    adapt(
        socks / "client.rs",
        {
            "use tokio::net::TcpStream;": "use nym_browser_ipc::Stream as LocalStream;",
            "TcpStream": "LocalStream",
            "use std::net::SocketAddr;": "use nym_browser_ipc::SocketAddr;",
            "New connection from: {}": "New connection from: {:?}",
            "Authenticating w/ {}": "Authenticating w/ {:?}",
            ".ip()": "",
            "stream.peer_addr()": "nym_browser_ipc::peer_addr(&stream)",
            "peer_addr.to_string()": 'format!("{peer_addr:?}")',
        },
    )
    adapt(
        relay / "mod.rs",
        {
            "use tokio::{net::TcpStream, sync::Notify};": "use nym_browser_ipc::Stream as LocalStream;\nuse tokio::sync::Notify;",
            "TcpStream": "LocalStream",
            "self.socket.take().unwrap().into_split()": "tokio::io::split(self.socket.take().unwrap())",
            "write_half.reunite(read_half).unwrap()": "read_half.unsplit(write_half)",
        },
    )
    for direction, half in (("inbound", "ReadHalf"), ("outbound", "WriteHalf")):
        adapt(
            relay / f"{direction}.rs",
            {
                f"net::tcp::Owned{half}, ": "",
                f"Owned{half}": f"tokio::io::{half}<nym_browser_ipc::Stream>",
            },
        )
    adapt(
        relay / "outbound.rs",
        {
            "use tokio::io::AsyncWriteExt;": "",
            "writer.write_all(&connection_message.payload)": "nym_browser_ipc::write_payload(writer, &connection_message.payload)",
        },
    )
