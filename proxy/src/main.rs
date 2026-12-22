mod account;
mod fast;
mod mixnet;
mod options;
mod vault;

use anyhow::{Context, Result, ensure};
use serde_json::json;
use std::{env, io, path::PathBuf, time::Duration};
use tokio::time::timeout;
use tokio_util::sync::CancellationToken;
use zeroize::Zeroizing;

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "snake_case")]
enum Progress {
    LoginTimeout,
    BandwidthOpening,
    BandwidthStarting,
    BandwidthWaiting,
    MixnetBuilding,
    MixnetBuildFailed,
    MixnetConnecting,
    MixnetConnectFailed,
    MixnetConnected,
    #[cfg(unix)]
    GatewaySocket,
    GatewayUnavailable,
    GatewayTimeout,
    GatewayConnectFailed,
    GatewayRegistrationFailed,
    GatewayAuthFailed,
    GatewayBandwidthFailed,
    TopologyFailed,
    TopologyTimeout,
    FastStarting,
    FastStartFailed,
    FastRegistering,
    FastRegistrationFailed,
    FastRegistered,
    TunnelStarting,
    TunnelStartFailed,
    TunnelHandshake,
    TunnelHandshakeFailed,
    TunnelEntryFailed,
    TunnelExitFailed,
    TunnelEstablished,
    SocksBindFailed,
    RouteMismatch,
}

impl Progress {
    fn emit(self) {
        use io::Write;
        let mut out = io::stdout().lock();
        let _ = writeln!(out, "{}", json!({"progress": self})).and_then(|_| out.flush());
    }
}

#[cfg(target_os = "linux")]
fn watch_parent() -> Result<()> {
    nix::sys::prctl::set_pdeathsig(nix::sys::signal::Signal::SIGKILL)?;
    ensure!(nix::unistd::getppid().as_raw() > 1);
    Ok(())
}

#[cfg(target_os = "macos")]
fn watch_parent() -> Result<()> {
    let parent = nix::unistd::getppid();
    ensure!(parent.as_raw() > 1);
    std::thread::spawn(move || {
        while nix::unistd::getppid() == parent {
            std::thread::sleep(Duration::from_millis(200));
        }
        std::process::exit(1);
    });
    Ok(())
}

#[cfg(windows)]
fn watch_parent() -> Result<()> {
    use nym_windows::process::ProcessSnapshot;
    use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
    use windows_sys::Win32::System::{
        Diagnostics::ToolHelp::TH32CS_SNAPPROCESS,
        Threading::{INFINITE, OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject},
    };

    let parent = ProcessSnapshot::new(TH32CS_SNAPPROCESS, 0)?
        .processes()
        .filter_map(Result::ok)
        .find(|p| p.pid == std::process::id())
        .context("parent")?
        .parent_pid;
    let handle = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, parent) };
    ensure!(!handle.is_null());
    let handle = unsafe { OwnedHandle::from_raw_handle(handle) };
    std::thread::spawn(move || {
        unsafe { WaitForSingleObject(handle.as_raw_handle(), INFINITE) };
        std::process::exit(1);
    });
    Ok(())
}

async fn run() -> Result<()> {
    watch_parent()?;
    let mode = env::args().nth(1).context("invalid")?;
    if matches!(mode.as_str(), "seal-login" | "unlock-login") {
        return vault::run(&mode);
    }
    let profile = if mode == "mixnet" || mode == "check-options" {
        let mut line = String::new();
        io::stdin().read_line(&mut line)?;
        let parsed = options::Options::parse(&line);
        if mode == "check-options" {
            println!("{}", json!({"error":parsed.err().map(|e| e.to_string())}));
            return Ok(());
        }
        Some(parsed.context("settings")?)
    } else {
        None
    };
    ensure!(matches!(mode.as_str(), "fast" | "mixnet"), "invalid");
    let socket = PathBuf::from(env::var_os("NYM_BROWSER_SOCKET").context("unavailable")?);
    let mut phrase = Zeroizing::new(String::new());
    io::stdin().read_line(&mut phrase)?;
    let account = timeout(Duration::from_secs(45), account::login(phrase.trim()))
        .await
        .inspect_err(|_| Progress::LoginTimeout.emit())??;
    drop(phrase);
    println!("{}", json!({"authenticated": true}));

    let cancel = CancellationToken::new();
    let sender = account
        .bandwidth(&mode, cancel.clone())
        .await
        .map_err(anyhow::Error::msg)?;
    println!("{}", json!({"bandwidth": true}));
    let route = async {
        if let Some(options) = profile {
            let token = nym_task::ShutdownToken::new_from_tokio_token(cancel.clone());
            mixnet::serve(sender, token, options)
                .await
                .context("gateway")
        } else {
            fast::serve(
                socket,
                sender,
                cancel.clone(),
                env::args().nth(2).as_deref() == Some("--select"),
            )
            .await
            .context("tunnel")
        }
    };
    tokio::select! {
        result = route => result,
        result = account.watch() => result,
        _ = cancel.cancelled() => anyhow::bail!("unavailable"),
    }
}

#[tokio::main]
async fn main() {
    let _ = rustls::crypto::aws_lc_rs::default_provider().install_default();
    if let Err(error) = run().await {
        let code = error.to_string();
        let safe = match code.as_str() {
            "invalid"
            | "subscription"
            | "devices"
            | "bandwidth"
            | "gateway"
            | "tunnel"
            | "settings"
            | "bandwidth_storage"
            | "bandwidth_fetch"
            | "bandwidth_unavailable"
            | "bandwidth_timeout" => code.as_str(),
            _ => "unavailable",
        };
        println!("{}", json!({"error": safe}));
        std::process::exit(1);
    }
}
