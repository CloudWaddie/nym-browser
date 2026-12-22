use crate::Progress;
use anyhow::{Context, Result, ensure};
use bip39::Mnemonic;
use nym_bandwidth_controller::{
    BandwidthController, TicketType, config::BandwidthControllerConfig,
    error::BandwidthControllerError, requests::BandwidthControllerRequestSender,
};
use nym_credential_storage::persistent_storage::PersistentStorage;
use nym_sdk::mixnet::ed25519::{KeyPair, PrivateKey};
use nym_task::ShutdownToken;
use nym_vpn_account::{VpnAccount, derive_ecash_keypair};
use nym_vpn_api_client::{
    VpnApiClient,
    response::{NymVpnAccountStatusResponse, NymVpnDeviceStatus},
    types::{Device, VpnAccountMode},
};
use nym_vpn_credential_fetcher::VpnApiCredentialFetcher;
#[cfg(unix)]
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::{
    env, fs,
    io::Write,
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use tokio::time::{sleep, timeout};
use tokio_util::sync::CancellationToken;
use zeroize::Zeroizing;

#[cfg(test)]
mod tests;

pub struct Account {
    api: VpnApiClient,
    account: VpnAccount,
    device: Device,
    data: PathBuf,
}

fn bandwidth_error(error: BandwidthControllerError) -> &'static str {
    match error {
        BandwidthControllerError::CredentialStorageError(_) => "bandwidth_storage",
        BandwidthControllerError::TicketbookFetchFailed { .. }
        | BandwidthControllerError::CredentialFetcherError(_) => "bandwidth_fetch",
        BandwidthControllerError::TicketbooksUnavailable => "bandwidth_unavailable",
        _ => "bandwidth",
    }
}

fn device(data: &Path) -> Result<Device> {
    let path = data.join("device.key");
    if !path.exists() {
        let key = PrivateKey::new(&mut rand::rng());
        let mut options = fs::OpenOptions::new();
        #[cfg(unix)]
        options.mode(0o600);
        options
            .create_new(true)
            .write(true)
            .open(&path)?
            .write_all(&*Zeroizing::new(key.to_bytes()))?;
    }
    let bytes = Zeroizing::new(fs::read(path)?);
    Ok(KeyPair::from(PrivateKey::from_bytes(&bytes)?).into())
}

pub async fn login(code: &str) -> Result<Account> {
    ensure!(code.split_whitespace().count() == 24, "invalid");
    let account = VpnAccount::new(
        Mnemonic::parse(code).context("invalid")?,
        VpnAccountMode::Api,
    )?;
    let api = VpnApiClient::new(vec!["https://nymvpn.com/api/".parse()?], None)?;
    let data = PathBuf::from(env::var_os("HOME").context("unavailable")?)
        .join("accounts")
        .join(account.id());
    authorize(account, api, data).await
}

async fn authorize(account: VpnAccount, api: VpnApiClient, data: PathBuf) -> Result<Account> {
    let summary = api.get_account_summary(&account).await.map_err(|e| {
        if e.is_account_not_found() {
            anyhow::anyhow!("invalid")
        } else {
            anyhow::anyhow!("unavailable")
        }
    })?;
    ensure!(
        summary.account.status == NymVpnAccountStatusResponse::Active
            && summary.subscription.is_active,
        "subscription"
    );
    let mut directory = fs::DirBuilder::new();
    #[cfg(unix)]
    directory.mode(0o700);
    directory.recursive(true).create(&data)?;
    #[cfg(windows)]
    nym_browser_ipc::protect_directory(&data)?;
    let device = device(&data)?;
    let id = device.identity_key().to_string();
    let devices = api.get_active_devices(&account).await?;
    if !devices
        .items
        .iter()
        .any(|d| d.device_identity_key == id && d.status == NymVpnDeviceStatus::Active)
    {
        ensure!(summary.devices.remaining > 0, "devices");
        let registered = api
            .register_device(&account, &device)
            .await
            .context("devices")?;
        ensure!(
            registered.device_identity_key == id && registered.status == NymVpnDeviceStatus::Active,
            "devices"
        );
    }
    Ok(Account {
        api,
        account,
        device,
        data,
    })
}

impl Account {
    pub async fn watch(&self) -> Result<()> {
        loop {
            sleep(Duration::from_secs(900)).await;
            let summary = timeout(
                Duration::from_secs(45),
                self.api
                    .get_account_summary_with_device(&self.account.id(), &self.device),
            )
            .await??;
            ensure!(
                summary.account_active()
                    && summary.subscription_active()
                    && summary
                        .active_device
                        .is_some_and(|d| d.status == NymVpnDeviceStatus::Active),
                "subscription"
            );
        }
    }

    pub async fn bandwidth(
        &self,
        mode: &str,
        cancel: CancellationToken,
    ) -> Result<BandwidthControllerRequestSender, &'static str> {
        let types = if mode == "fast" {
            vec![TicketType::V1WireguardEntry, TicketType::V1WireguardExit]
        } else {
            vec![TicketType::V1MixnetEntry]
        };
        let mnemonic =
            Mnemonic::parse(self.account.get_mnemonic().as_str()).map_err(|_| "bandwidth")?;
        let keys = derive_ecash_keypair(mnemonic).map_err(|_| "bandwidth")?;
        Progress::BandwidthOpening.emit();
        let fetcher = VpnApiCredentialFetcher::new(
            self.api.clone(),
            self.account.id(),
            keys,
            self.device.clone(),
            &self.data,
            cancel.child_token(),
        )
        .await
        .map_err(|_| "bandwidth_storage")?;
        let storage = PersistentStorage::new(self.data.join("tickets.sqlite"), None)
            .await
            .map_err(|_| "bandwidth_storage")?;
        Progress::BandwidthStarting.emit();
        let controller = BandwidthController::new(storage).with_config(BandwidthControllerConfig {
            managed_ticket_types: types.clone(),
            ..Default::default()
        });
        let sender = controller.get_request_sender();
        tokio::spawn(controller.run(ShutdownToken::new_from_tokio_token(cancel)));
        timeout(Duration::from_secs(120), async {
            sender.set_credential_fetcher(Arc::new(fetcher)).await?;
            Progress::BandwidthWaiting.emit();
            sender.wait_for_ticketbooks(types).await
        })
        .await
        .map_err(|_| "bandwidth_timeout")?
        .map_err(bandwidth_error)?;
        Ok(sender)
    }
}
