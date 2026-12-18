use crate::options::Options;
use anyhow::{Context, Result, ensure};
use nym_bandwidth_controller::requests::BandwidthControllerRequestSender;
use nym_sdk::mixnet::{MixnetClientBuilder, Recipient};
use nym_task::{ShutdownToken, ShutdownTracker};
use serde_json::json;
use std::io;

pub async fn serve(
    sender: BandwidthControllerRequestSender,
    token: ShutdownToken,
    mut options: Options,
) -> Result<()> {
    let mut line = String::new();
    io::stdin().read_line(&mut line)?;
    let (entry, provider) = line.trim().split_once(' ').context("gateway")?;
    let exit = provider.parse::<Recipient>()?.gateway().to_string();
    ensure!(entry != exit);
    options.socks.provider_mix_address = provider.to_owned();
    let client = MixnetClientBuilder::new_ephemeral()
        .request_gateway(entry.to_owned())
        .force_tls(true)
        .enable_credentials_mode()
        .with_custom_bandwidth_provider(Box::new(sender))
        .custom_shutdown(ShutdownTracker::new_from_external_shutdown_token(token))
        .with_wait_for_gateway(options.wait_for_gateway)
        .with_wait_for_initial_topology(options.wait_for_initial_topology)
        .debug_config(options.debug)
        .socks5_config(options.socks)
        .build()?
        .connect_to_mixnet_via_socks5()
        .await?;
    ensure!(client.nym_address().gateway().to_string() == entry);
    println!("{}", json!({"entry": entry, "exit": exit}));
    std::future::pending().await
}

#[test]
fn test_client_stats() {
    let config = Options::parse("{}").unwrap().debug;
    assert!(!config.stats_reporting.enabled);
    assert!(!config.traffic.disable_mix_hops);
    assert!(!config.traffic.disable_main_poisson_packet_distribution);
    assert!(!config.traffic.deterministic_route_selection);
    assert!(!config.traffic.average_packet_delay.is_zero());
    assert!(!config.traffic.message_sending_average_delay.is_zero());
    assert!(!config.cover_traffic.disable_loop_cover_traffic_stream);
    assert!(
        !config
            .cover_traffic
            .loop_cover_traffic_average_delay
            .is_zero()
    );
    assert!(config.traffic.secondary_packet_size.is_none());
    assert_eq!(config.cover_traffic.cover_traffic_primary_size_ratio, 1.0);
}
