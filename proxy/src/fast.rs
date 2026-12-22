use crate::Progress;
use anyhow::{Context, Result, ensure};
use nym_bandwidth_controller::{TicketType, requests::BandwidthControllerRequestSender};
use nym_browser_ipc::{Listener, Stream};
use nym_network_defaults::{
    NymNetworkDetails,
    wireguard::{WG_METADATA_PORT, WG_TUN_DEVICE_IP_ADDRESS_V4},
};
use nym_sdk::mixnet::ed25519;
use nym_sdk_session::{GatewaySpec, HopConfig, Session, SessionConfig, SessionError};
use nym_smoldvpn::{
    NotEstablished, PeerConfig, ProviderCredentialSource, TopupConfig, Tunnel, TunnelBuilder,
};
use serde_json::json;
use std::{
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
    path::PathBuf,
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
    time::timeout,
};
use tokio_util::sync::CancellationToken;

fn peer(hop: HopConfig) -> PeerConfig {
    PeerConfig {
        gateway_public_key: hop.wg_config.public_key,
        client_private_key: hop.client_private_key,
        preshared_key: Some(*hop.wg_config.psk.as_bytes()),
        endpoint: hop.wg_config.endpoint,
        assigned_ipv4: hop.wg_config.private_ipv4,
        assigned_ipv6: Some(hop.wg_config.private_ipv6),
    }
}

fn selected_gateways(line: &str) -> Result<(GatewaySpec, GatewaySpec)> {
    let (entry, exit) = line.trim().split_once(' ').context("gateway")?;
    let entry = ed25519::PublicKey::from_base58_string(entry)?;
    let exit = ed25519::PublicKey::from_base58_string(exit)?;
    ensure!(entry != exit);
    Ok((GatewaySpec::Identity(entry), GatewaySpec::Identity(exit)))
}

fn registration_failure(error: &SessionError) -> Progress {
    match error {
        SessionError::GatewayNotFound(_) | SessionError::NoWireguardGateway => {
            Progress::GatewayUnavailable
        }
        SessionError::SameGatewaySelected(_) => Progress::RouteMismatch,
        _ => Progress::FastRegistrationFailed,
    }
}

fn handshake_failure(error: &NotEstablished) -> Progress {
    match (error.entry, error.exit) {
        (false, Some(true)) => Progress::TunnelEntryFailed,
        (true, Some(false)) => Progress::TunnelExitFailed,
        _ => Progress::TunnelHandshakeFailed,
    }
}

pub async fn serve(
    socket: PathBuf,
    sender: BandwidthControllerRequestSender,
    cancel: CancellationToken,
    select: bool,
) -> Result<()> {
    let (entry, exit) = if select {
        let mut line = String::new();
        std::io::stdin().read_line(&mut line)?;
        selected_gateways(&line)?
    } else {
        (GatewaySpec::Random, GatewaySpec::Random)
    };
    Progress::FastStarting.emit();
    let mut config = SessionConfig::new(
        nym_vpn_account::generate_mnemonic()?,
        NymNetworkDetails::new_mainnet(),
        std::env::var_os("HOME").context("home")?.into(),
    )
    .with_bandwidth_provider(Arc::new(sender));
    config.reuse_registrations = false;
    let session = Session::new(config, cancel.child_token())
        .await
        .inspect_err(|_| Progress::FastStartFailed.emit())?;
    Progress::FastRegistering.emit();
    let reg = session
        .register_two_hop(&entry, &exit)
        .await
        .inspect_err(|error| registration_failure(error).emit())?;
    let exit = reg
        .exit
        .context("exit")
        .inspect_err(|_| Progress::FastRegistrationFailed.emit())?;
    if reg.entry.gateway_identity == exit.gateway_identity {
        Progress::RouteMismatch.emit();
        anyhow::bail!("tunnel");
    }
    Progress::FastRegistered.emit();
    let endpoints = json!({"entry": reg.entry.gateway_identity.to_string(), "exit": exit.gateway_identity.to_string()});
    let source = ProviderCredentialSource::new(
        session.bandwidth_provider(),
        exit.gateway_identity,
        TicketType::V1WireguardExit,
    );
    let metadata = format!("http://{WG_TUN_DEVICE_IP_ADDRESS_V4}:{WG_METADATA_PORT}");
    Progress::TunnelStarting.emit();
    let tunnel = Arc::new(
        TunnelBuilder::two_hop(peer(reg.entry), peer(exit))
            .bandwidth_topup(TopupConfig::new(metadata), Arc::new(source))
            .cancellation_token(cancel.clone())
            .connect()
            .await
            .inspect_err(|_| Progress::TunnelStartFailed.emit())?,
    );
    Progress::TunnelHandshake.emit();
    tunnel
        .await_established(Duration::from_secs(20))
        .await
        .inspect_err(|error| handshake_failure(error).emit())?;
    Progress::TunnelEstablished.emit();
    let mut listener = Listener::bind(socket).inspect_err(|_| Progress::SocksBindFailed.emit())?;
    println!("{endpoints}");
    loop {
        let (stream, _) = listener.accept().await?;
        let tunnel = tunnel.clone();
        tokio::spawn(async move {
            let _ = proxy(stream, &tunnel).await;
        });
    }
}

#[test]
fn fast_failures_reveal_only_the_failed_stage() {
    let failure = registration_failure(&SessionError::GatewayNotFound("private".into()));
    assert_eq!(
        serde_json::to_value(failure).unwrap(),
        "gateway_unavailable"
    );
    for (entry, exit, expected) in [
        (false, false, Progress::TunnelHandshakeFailed),
        (false, true, Progress::TunnelEntryFailed),
        (true, false, Progress::TunnelExitFailed),
    ] {
        let failure = NotEstablished {
            entry,
            exit: Some(exit),
        };
        assert_eq!(handshake_failure(&failure), expected);
    }
}

fn public(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(ip) => {
            !ip.is_private()
                && !ip.is_loopback()
                && !ip.is_link_local()
                && !ip.is_multicast()
                && !ip.is_broadcast()
                && ip.octets()[0] != 0
                && !(ip.octets()[0] == 100 && (64..=127).contains(&ip.octets()[1]))
        }
        IpAddr::V6(ip) => ip.segments()[0] & 0xe000 == 0x2000,
    }
}

async fn request(stream: &mut (impl AsyncRead + AsyncWrite + Unpin)) -> Result<(String, u16)> {
    ensure!(stream.read_u8().await? == 5);
    let mut methods = vec![0; stream.read_u8().await? as usize];
    stream.read_exact(&mut methods).await?;
    ensure!(methods.contains(&0));
    stream.write_all(&[5, 0]).await?;
    let mut header = [0; 4];
    stream.read_exact(&mut header).await?;
    ensure!(header[..3] == [5, 1, 0]);
    let host = match header[3] {
        1 => Ipv4Addr::from(stream.read_u32().await?).to_string(),
        4 => Ipv6Addr::from(stream.read_u128().await?).to_string(),
        3 => {
            let mut name = vec![0; stream.read_u8().await? as usize];
            stream.read_exact(&mut name).await?;
            ensure!(
                !name.is_empty()
                    && name
                        .iter()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-'))
            );
            String::from_utf8(name)?
        }
        _ => anyhow::bail!("address"),
    };
    ensure!(host.parse().map(public).unwrap_or(true));
    Ok((host, stream.read_u16().await?))
}

async fn proxy(mut stream: Stream, tunnel: &Tunnel) -> Result<()> {
    let mut remote = timeout(Duration::from_secs(40), async {
        let (host, port) = request(&mut stream).await?;
        let ip = tunnel
            .resolve(&host)
            .await?
            .into_iter()
            .find(|ip| public(*ip))
            .context("address")?;
        Ok::<_, anyhow::Error>(tunnel.tcp_connect((ip, port).into()).await?)
    })
    .await??;
    stream.write_all(&[5, 0, 0, 1, 0, 0, 0, 0, 0, 0]).await?;
    #[cfg(unix)]
    tokio::io::copy_bidirectional(&mut stream, &mut remote).await?;
    #[cfg(windows)]
    {
        let (mut browser_rx, mut browser_tx) = tokio::io::split(stream);
        let (mut remote_rx, mut remote_tx) = tokio::io::split(&mut remote);
        tokio::select! {
            result = tokio::io::copy(&mut browser_rx, &mut remote_tx) => result?,
            result = tokio::io::copy(&mut remote_rx, &mut browser_tx) => result?,
        };
    }
    Ok(())
}

#[test]
fn selected_pair_uses_exact_distinct_gateway_identities() {
    let entry = "5XjrYTRu5j5npwtMenq5vanVtDBREu3iX5yymS8qxnu9";
    let exit = "5ZWdDN9pQ18vYkYYs5ZERh4P4JLtMiijscZ6FvwSfVxR";
    let (GatewaySpec::Identity(first), GatewaySpec::Identity(last)) =
        selected_gateways(&format!("{entry} {exit}\n")).unwrap()
    else {
        panic!("expected exact identities");
    };
    assert_eq!(first.to_string(), entry);
    assert_eq!(last.to_string(), exit);
    assert!(selected_gateways(&format!("{entry} {entry}")).is_err());
    assert!(selected_gateways("NL CH").is_err());
    assert!(selected_gateways("").is_err());
}

#[tokio::test]
async fn test_fast_denies_loopback_and_non_connect_commands() {
    for bytes in [
        &b"\x05\x01\x00\x01\x7f\x00\x00\x01\x01\xbb"[..],
        b"\x05\x03\x00\x01",
    ] {
        let (mut client, mut server) = tokio::io::duplex(256);
        client.write_all(b"\x05\x01\x00").await.unwrap();
        client.write_all(bytes).await.unwrap();
        client.shutdown().await.unwrap();
        assert!(request(&mut server).await.is_err());
    }
}

#[tokio::test]
async fn test_invalid_dns_name_is_not_forwarded() {
    let (mut client, mut server) = tokio::io::duplex(256);
    client
        .write_all(b"\x05\x01\x00\x05\x01\x00\x03\x13name\r\nHeader: value\x01\xbb")
        .await
        .unwrap();
    client.shutdown().await.unwrap();
    assert!(request(&mut server).await.is_err());
}

#[tokio::test]
async fn local_listener_is_exclusive_and_forwards_hostnames() {
    #[cfg(unix)]
    let directory = tempfile::tempdir().unwrap();
    #[cfg(unix)]
    let name = directory.path().join("socks");
    #[cfg(windows)]
    let name = format!(r"\\.\pipe\nym-{:032x}", rand::random::<u128>());
    let mut listener = Listener::bind(&name).unwrap();
    assert!(Listener::bind(&name).is_err());

    timeout(Duration::from_secs(5), async {
        for _ in 0..10 {
            #[cfg(unix)]
            let mut client = Stream::connect(&name).await.unwrap();
            #[cfg(windows)]
            let mut client = {
                use tokio::net::windows::named_pipe::{ClientOptions, PipeMode};
                ClientOptions::new()
                    .pipe_mode(PipeMode::Message)
                    .open(&name)
                    .unwrap()
            };
            let (mut server, peer) = listener.accept().await.unwrap();
            #[cfg(windows)]
            assert_eq!(peer, std::process::id());
            #[cfg(unix)]
            assert!(peer.is_unnamed());
            client
                .write_all(b"\x05\x01\x00\x05\x01\x00\x03\x07nym.com\x01\xbb")
                .await
                .unwrap();
            assert_eq!(request(&mut server).await.unwrap(), ("nym.com".into(), 443));
            let mut response = [0; 2];
            client.read_exact(&mut response).await.unwrap();
            assert_eq!(response, [5, 0]);
            let (reader, mut writer) = tokio::io::split(server);
            let payload = vec![37; 70_000];
            let mut received = vec![0; payload.len()];
            tokio::try_join!(
                nym_browser_ipc::write_payload(&mut writer, &payload),
                client.read_exact(&mut received)
            )
            .unwrap();
            assert_eq!(received, payload);
            drop(reader.unsplit(writer));
        }
    })
    .await
    .unwrap();
}

#[cfg(windows)]
#[tokio::test]
async fn rejects_nonlocal_or_malformed_pipe_names() {
    for name in [
        r"\\remote\pipe\nym-0123456789abcdef0123456789abcdef",
        r"\\.\pipe\nym-0123456789ABCDEF0123456789ABCDEF",
        r"\\.\pipe\nym-0123456789abcdef0123456789abcdef\extra",
        r"\\.\pipe\nym-1234",
        "127.0.0.1:1080",
    ] {
        assert!(matches!(
            Listener::bind(name),
            Err(e) if e.kind() == std::io::ErrorKind::InvalidInput
        ));
    }
}
