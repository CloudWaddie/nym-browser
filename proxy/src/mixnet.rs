use anyhow::{Context, Result, ensure};
use nym_bandwidth_controller::requests::BandwidthControllerRequestSender;
use nym_client_core_config_types::DebugConfig;
use nym_sdk::mixnet::{MixnetClientBuilder, Recipient, Socks5};
use nym_task::{ShutdownToken, ShutdownTracker};
use serde_json::json;
use std::io;

fn traffic() -> DebugConfig {
    let mut config = DebugConfig::default();
    config.stats_reporting.enabled = false;
    config.traffic.disable_main_poisson_packet_distribution = false;
    config.traffic.disable_mix_hops = false;
    config.traffic.deterministic_route_selection = false;
    config.traffic.secondary_packet_size = None;
    config.cover_traffic.disable_loop_cover_traffic_stream = false;
    config.cover_traffic.cover_traffic_primary_size_ratio = 1.0;
    config
}

pub async fn serve(sender: BandwidthControllerRequestSender, token: ShutdownToken) -> Result<()> {
    let mut line = String::new();
    io::stdin().read_line(&mut line)?;
    let (entry, provider) = line.trim().split_once(' ').context("gateway")?;
    let exit = provider.parse::<Recipient>()?.gateway().to_string();
    ensure!(entry != exit);
    let mut socks = Socks5::new(provider);
    socks.send_anonymously = true;
    let client = MixnetClientBuilder::new_ephemeral()
        .request_gateway(entry.to_owned())
        .force_tls(true)
        .enable_credentials_mode()
        .with_custom_bandwidth_provider(Box::new(sender))
        .custom_shutdown(ShutdownTracker::new_from_external_shutdown_token(token))
        .debug_config(traffic())
        .socks5_config(socks)
        .build()?
        .connect_to_mixnet_via_socks5()
        .await?;
    ensure!(client.nym_address().gateway().to_string() == entry);
    println!("{}", json!({"entry": entry, "exit": exit}));
    std::future::pending().await
}

#[test]
fn test_client_stats() {
    let config = traffic();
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
