use super::*;
use serde_json::json;
use wiremock::{
    Mock, MockServer, ResponseTemplate,
    matchers::{method, path},
};

#[tokio::test]
async fn subscription_required_before_device_registration() {
    let _ = rustls::crypto::aws_lc_rs::default_provider().install_default();
    let server = MockServer::start().await;
    let tmp = tempfile::tempdir().unwrap();
    let api = VpnApiClient::new(
        vec![format!("{}/api/", server.uri()).parse().unwrap()],
        None,
    )
    .unwrap();
    let data = tmp.path().join("private");
    for active in [false, true] {
        let account = VpnAccount::new(
            nym_vpn_account::generate_mnemonic().unwrap(),
            VpnAccountMode::Api,
        )
        .unwrap();
        let base = format!("/api/public/v1/account/{}", account.id());
        let summary = json!({
            "account": {"account_addr": account.id(), "created_on_utc":"", "last_updated_utc":"", "auth_methods":[], "status":"active"},
            "subscription": {"isActive": active},
            "devices": {"active":0,"remaining":1,"max":1},
            "fairUsage":{"usedGB":0,"limitGB":0}
        });
        Mock::given(method("GET"))
            .and(path(format!("{base}/summary")))
            .respond_with(ResponseTemplate::new(200).set_body_json(summary))
            .up_to_n_times(1)
            .expect(1)
            .mount(&server)
            .await;
        if !active {
            let result = authorize(account, api.clone(), data.clone()).await;
            assert_eq!(result.err().unwrap().to_string(), "subscription");
            assert!(!data.exists());
            for request in server.received_requests().await.unwrap() {
                assert_eq!(request.method.as_str(), "GET");
                assert!(!request.url.path().contains("/device"));
            }
            continue;
        }
        fs::create_dir(&data).unwrap();
        let identity = device(&data).unwrap().identity_key().to_string();
        Mock::given(method("GET"))
            .and(path(format!("{base}/device/active")))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "totalItems":0,"page":1,"pageSize":10,"items":[]
            })))
            .expect(1)
            .mount(&server)
            .await;
        Mock::given(method("POST")).and(path(format!("{base}/device")))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "created_on_utc":"","last_updated_utc":"","device_identity_key":identity,"status":"active"
            }))).expect(1).mount(&server).await;
        let valid = authorize(account, api.clone(), data.clone()).await.unwrap();
        assert_eq!(valid.device.identity_key().to_string(), identity);
    }
}
