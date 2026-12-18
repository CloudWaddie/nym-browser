use anyhow::{Result, ensure};
use nym_client_core_config_types::DebugConfig;
use nym_sdk::mixnet::{Socks5, ed25519};
use serde_json::{Value, json};

pub struct Options {
    pub debug: DebugConfig,
    pub socks: Socks5,
    pub wait_for_gateway: bool,
    pub wait_for_initial_topology: bool,
}

fn check(field: &Value, value: &Value) -> Result<()> {
    let default = &field["value"];
    if let Some(choices) = field["choices"].as_object() {
        ensure!(
            (default.is_null() && value.is_null())
                || value
                    .as_str()
                    .is_some_and(|s| !s.is_empty() && choices.contains_key(s)),
            "Choose one of the listed packet sizes."
        );
    } else if default.is_boolean() {
        ensure!(value.is_boolean(), "Expected an on or off value.");
    } else if default.is_string() {
        let s = value
            .as_str()
            .ok_or_else(|| anyhow::anyhow!("Invalid gateway."))?;
        if field["kind"] == "country" {
            ensure!(
                s.is_empty() || (s.len() == 2 && s.bytes().all(|b| b.is_ascii_uppercase())),
                "Choose a two-letter country code."
            );
        } else {
            ensure!(
                s.is_empty()
                    || (s.len() <= 44 && ed25519::PublicKey::from_base58_string(s).is_ok()),
                "Enter a valid gateway identity or leave it empty."
            );
        }
    } else if !default.is_null() || !value.is_null() {
        let min = field["min"].as_f64().unwrap();
        let max = field["max"].as_f64().unwrap();
        ensure!(
            value.as_f64().is_some_and(|n| n >= min && n <= max)
                && (field["step"].is_number() || value.is_u64()),
            "Enter a number from {min} to {max}."
        );
    }
    Ok(())
}

impl Options {
    pub fn parse(input: &str) -> Result<Self> {
        let mut values = serde_json::from_str::<serde_json::Map<String, Value>>(input)?;
        let schema: Vec<Value> = serde_json::from_str(include_str!("../options.json"))?;
        let mut settings = json!({});
        for group in schema {
            for field in group["fields"].as_array().unwrap() {
                let id = field["id"].as_str().unwrap();
                let (section, name) = id.split_once('.').unwrap();
                let mut value = values.remove(id).unwrap_or_else(|| field["value"].clone());
                check(field, &value)
                    .map_err(|e| anyhow::anyhow!("{}: {e}", field["label"].as_str().unwrap()))?;
                match field["unit"].as_str() {
                    Some("ms") if section == "traffic" => {
                        value = json!(std::time::Duration::from_millis(value.as_u64().unwrap()));
                    }
                    Some(unit @ ("ms" | "s")) => value = json!(format!("{value}{unit}")),
                    _ => {}
                }
                settings[section][name] = value;
            }
        }
        ensure!(
            values.is_empty(),
            "Unknown option. Restore defaults and try again."
        );
        let route = settings["route"].take();
        ensure!(
            route["entry_id"] == "" || route["entry_id"] != route["exit_id"],
            "Entry and exit identities must be different."
        );
        let client = settings["client"].take();
        let mut socks = Socks5::new("");
        socks.send_anonymously = settings["socks"]["send_anonymously"] == true;
        socks.socks5_debug = serde_json::from_value(settings["socks5_debug"].take())?;
        let mut debug: DebugConfig = serde_json::from_value(json!({
            "traffic": settings["traffic"],
            "cover_traffic": settings["cover_traffic"],
            "gateway_connection": settings["gateway_connection"],
            "acknowledgements": settings["acknowledgements"],
            "topology": settings["topology"],
            "reply_surbs": settings["reply_surbs"],
        }))?;
        debug.stats_reporting.enabled = false;
        ensure!(
            debug.validate(),
            "Primary and secondary packet sizes must be different."
        );
        let reply = &debug.reply_surbs;
        ensure!(
            reply.minimum_reply_surb_storage_threshold + reply.minimum_reply_surb_threshold_buffer
                < reply.maximum_reply_surb_storage_threshold,
            "Maximum stored blocks must exceed the minimum plus the extra reserve."
        );
        ensure!(
            reply.minimum_reply_surb_request_size <= reply.maximum_reply_surb_request_size,
            "Minimum request size cannot exceed the maximum."
        );
        ensure!(
            reply.maximum_reply_surb_rerequest_waiting_period
                <= reply.maximum_reply_surb_drop_waiting_period,
            "The retry wait cannot exceed the time to discard unanswered requests."
        );
        Ok(Self {
            debug,
            socks,
            wait_for_gateway: client["wait_for_gateway"] == true,
            wait_for_initial_topology: client["wait_for_initial_topology"] == true,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_match_the_pinned_sdk_except_for_privacy_overrides() {
        let profile = Options::parse("{}").unwrap();
        let mut sdk = DebugConfig::default();
        sdk.stats_reporting.enabled = false;
        sdk.cover_traffic.cover_traffic_primary_size_ratio = 1.0;
        assert_eq!(profile.debug, sdk);
        assert_eq!(profile.socks.socks5_debug, Socks5::new("").socks5_debug);
        assert!(profile.socks.send_anonymously);
    }

    #[test]
    fn maps_overrides_to_typed_sdk_settings() {
        let profile = Options::parse(
            r#"{
            "traffic.average_packet_delay":42,
            "traffic.secondary_packet_size":"extended8",
            "traffic.maximum_number_of_retransmissions":0,
            "cover_traffic.loop_cover_traffic_average_delay":800,
            "cover_traffic.cover_traffic_primary_size_ratio":0.55,
            "gateway_connection.gateway_response_timeout":44,
            "client.wait_for_gateway":true,
            "topology.minimum_mixnode_performance":81,
            "acknowledgements.ack_wait_multiplier":2.7,
            "socks5_debug.connection_start_surbs":12,
            "reply_surbs.maximum_reply_key_age":99
        }"#,
        )
        .unwrap();
        let config = profile.debug;
        assert_eq!(config.traffic.average_packet_delay.as_millis(), 42);
        assert!(config.traffic.secondary_packet_size.is_some());
        assert_eq!(config.traffic.maximum_number_of_retransmissions, Some(0));
        assert_eq!(
            config
                .cover_traffic
                .loop_cover_traffic_average_delay
                .as_millis(),
            800
        );
        assert_eq!(config.cover_traffic.cover_traffic_primary_size_ratio, 0.55);
        assert_eq!(
            config.gateway_connection.gateway_response_timeout.as_secs(),
            44
        );
        assert!(profile.wait_for_gateway);
        assert_eq!(config.topology.minimum_mixnode_performance, 81);
        assert_eq!(config.acknowledgements.ack_wait_multiplier, 2.7);
        assert_eq!(profile.socks.socks5_debug.connection_start_surbs, 12);
        assert_eq!(config.reply_surbs.maximum_reply_key_age.as_secs(), 99);
    }

    #[test]
    fn rejects_conflicts_and_untrusted_fields() {
        for invalid in [
            r#"{"traffic.primary_packet_size":"ack"}"#,
            r#"{"traffic.secondary_packet_size":"regular"}"#,
            r#"{"traffic.average_packet_delay":2.5}"#,
            r#"{"cover_traffic.loop_cover_traffic_average_delay":0}"#,
            r#"{"route.entry_id":"invalid"}"#,
            r#"{"route.exit_country":"XYZ"}"#,
            r#"{"reply_surbs.minimum_reply_surb_storage_threshold":250}"#,
            r#"{"stats_reporting.enabled":true}"#,
            r#"{"client.disabled_credentials_mode":true}"#,
            r#"{"socks.bind_address":"0.0.0.0:1080"}"#,
        ] {
            assert!(Options::parse(invalid).is_err(), "{invalid}");
        }
    }
}
