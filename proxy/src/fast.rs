use anyhow::{Context, Result, ensure};
use nym_bandwidth_controller::{TicketType, requests::BandwidthControllerRequestSender};
use nym_network_defaults::{
    NymNetworkDetails,
    wireguard::{WG_METADATA_PORT, WG_TUN_DEVICE_IP_ADDRESS_V4},
};
use nym_sdk_session::{GatewaySpec, HopConfig, Session, SessionConfig};
use nym_smoldvpn::{PeerConfig, ProviderCredentialSource, TopupConfig, Tunnel, TunnelBuilder};
use serde_json::json;
use std::{
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
    path::PathBuf,
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, copy_bidirectional},
    net::{UnixListener, UnixStream},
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

pub async fn serve(
    socket: PathBuf,
    sender: BandwidthControllerRequestSender,
    cancel: CancellationToken,
) -> Result<()> {
    let config = SessionConfig::new(
        nym_vpn_account::generate_mnemonic()?,
        NymNetworkDetails::new_mainnet(),
        socket.parent().context("socket")?.into(),
    )
    .with_bandwidth_provider(Arc::new(sender));
    let session = Session::new(config, cancel.child_token()).await?;
    let reg = session
        .register_two_hop(&GatewaySpec::Random, &GatewaySpec::Random)
        .await?;
    let exit = reg.exit.context("exit")?;
    ensure!(reg.entry.gateway_identity != exit.gateway_identity);
    let endpoints = json!({"entry": reg.entry.gateway_identity.to_string(), "exit": exit.gateway_identity.to_string()});
    let source = ProviderCredentialSource::new(
        session.bandwidth_provider(),
        exit.gateway_identity,
        TicketType::V1WireguardExit,
    );
    let metadata = format!("http://{WG_TUN_DEVICE_IP_ADDRESS_V4}:{WG_METADATA_PORT}");
    let tunnel = Arc::new(
        TunnelBuilder::two_hop(peer(reg.entry), peer(exit))
            .bandwidth_topup(TopupConfig::new(metadata), Arc::new(source))
            .cancellation_token(cancel.clone())
            .connect()
            .await?,
    );
    tunnel.await_established(Duration::from_secs(20)).await?;
    let listener = UnixListener::bind(socket)?;
    println!("{endpoints}");
    loop {
        let (stream, _) = listener.accept().await?;
        let tunnel = tunnel.clone();
        tokio::spawn(async move {
            let _ = proxy(stream, &tunnel).await;
        });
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

async fn proxy(mut stream: UnixStream, tunnel: &Tunnel) -> Result<()> {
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
    copy_bidirectional(&mut stream, &mut remote).await?;
    Ok(())
}

#[tokio::test]
async fn test_fast_denies_loopback_and_non_connect_commands() {
    for bytes in [
        &b"\x05\x01\x00\x01\x7f\x00\x00\x01\x01\xbb"[..],
        b"\x05\x03\x00\x01",
    ] {
        let (mut client, mut server) = UnixStream::pair().unwrap();
        client.write_all(b"\x05\x01\x00").await.unwrap();
        client.write_all(bytes).await.unwrap();
        client.shutdown().await.unwrap();
        assert!(request(&mut server).await.is_err());
    }
}

#[tokio::test]
async fn test_invalid_dns_name_is_not_forwarded() {
    let (mut client, mut server) = UnixStream::pair().unwrap();
    client
        .write_all(b"\x05\x01\x00\x05\x01\x00\x03\x13name\r\nHeader: value\x01\xbb")
        .await
        .unwrap();
    client.shutdown().await.unwrap();
    assert!(request(&mut server).await.is_err());
}
