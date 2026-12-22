use crate::{Progress, options::Options};
use anyhow::{Context, Result, ensure};
use nym_bandwidth_controller::requests::BandwidthControllerRequestSender;
use nym_client_core::error::ClientCoreError as Core;
use nym_gateway_client::error::GatewayClientError as Gateway;
use nym_sdk::mixnet::{MixnetClientBuilder, Recipient};
use nym_task::{ShutdownToken, ShutdownTracker};
use nym_topology::NymTopologyError as Topology;
use serde_json::json;
use std::io;

fn connection_failure(error: &nym_sdk::Error) -> Progress {
    let nym_sdk::Error::ClientCoreError(error) = error else {
        return Progress::MixnetConnectFailed;
    };
    match error {
        Core::GatewayClientError { source, .. } => match source.as_ref() {
            Gateway::Timeout => Progress::GatewayTimeout,
            Gateway::RegistrationFailure(_) | Gateway::NotRegistered => {
                Progress::GatewayRegistrationFailed
            }
            Gateway::AuthenticationFailure
            | Gateway::AuthenticationFailureWithPreexistingSharedKey
            | Gateway::NotAuthenticated => Progress::GatewayAuthFailed,
            Gateway::BandwidthControllerError(_)
            | Gateway::NotEnoughBandwidth(..)
            | Gateway::NoMoreBandwidthCredentials
            | Gateway::BandwidthBelowCutoffValue { .. } => Progress::GatewayBandwidthFailed,
            _ => Progress::GatewayConnectFailed,
        },
        Core::GatewayConnectionTimeout
        | Core::InsufficientNetworkTopology(Topology::TimedOutWaitingForGateway { .. }) => {
            Progress::GatewayTimeout
        }
        Core::GatewayConnectionFailure { .. } | Core::GatewayConnectionAbruptlyClosed => {
            Progress::GatewayConnectFailed
        }
        Core::NoGatewayWithId(_)
        | Core::NoGatewaysOnNetwork
        | Core::NoWssGateways
        | Core::UnsupportedWssProtocol { .. }
        | Core::InsufficientNetworkTopology(Topology::NonExistentGatewayError { .. }) => {
            Progress::GatewayUnavailable
        }
        Core::InsufficientNetworkTopology(Topology::TimedOutWaitingForTopology) => {
            Progress::TopologyTimeout
        }
        Core::InsufficientNetworkTopology(_) => Progress::TopologyFailed,
        _ => Progress::MixnetConnectFailed,
    }
}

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
    Progress::MixnetBuilding.emit();
    let builder = MixnetClientBuilder::new_ephemeral()
        .request_gateway(entry.to_owned())
        .force_tls(true)
        .enable_credentials_mode()
        .with_custom_bandwidth_provider(Box::new(sender))
        .custom_shutdown(ShutdownTracker::new_from_external_shutdown_token(token))
        .with_wait_for_gateway(options.wait_for_gateway)
        .with_wait_for_initial_topology(options.wait_for_initial_topology)
        .debug_config(options.debug)
        .socks5_config(options.socks);
    #[cfg(unix)]
    let builder = {
        let opened = std::sync::Once::new();
        builder.with_connection_fd_callback(std::sync::Arc::new(move |_| {
            opened.call_once(|| Progress::GatewaySocket.emit());
        }))
    };
    let client = builder
        .build()
        .inspect_err(|_| Progress::MixnetBuildFailed.emit())?;
    Progress::MixnetConnecting.emit();
    let client = client
        .connect_to_mixnet_via_socks5()
        .await
        .inspect_err(|error| connection_failure(error).emit())?;
    if client.nym_address().gateway().to_string() != entry {
        Progress::RouteMismatch.emit();
        anyhow::bail!("gateway");
    }
    Progress::MixnetConnected.emit();
    println!("{}", json!({"entry": entry, "exit": exit}));
    std::future::pending().await
}

#[test]
fn only_typed_sdk_failures_select_progress() {
    let gateway = |source| {
        connection_failure(
            &Core::GatewayClientError {
                gateway_id: "private".into(),
                source: Box::new(source),
            }
            .into(),
        )
    };
    assert_eq!(gateway(Gateway::Timeout), Progress::GatewayTimeout);
    assert_eq!(
        gateway(Gateway::NotRegistered),
        Progress::GatewayRegistrationFailed
    );
    assert_eq!(
        gateway(Gateway::AuthenticationFailure),
        Progress::GatewayAuthFailed
    );
    assert_eq!(
        gateway(Gateway::NotEnoughBandwidth(2, 9)),
        Progress::GatewayBandwidthFailed
    );
    assert_eq!(
        gateway(Gateway::GatewayError("timeout private 192.0.2.1".into())),
        Progress::GatewayConnectFailed
    );
    let timeout = Core::InsufficientNetworkTopology(Topology::TimedOutWaitingForTopology);
    assert_eq!(
        connection_failure(&timeout.into()),
        Progress::TopologyTimeout
    );
    assert_eq!(
        connection_failure(&Core::NoGatewayWithId("private".into()).into()),
        Progress::GatewayUnavailable
    );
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
