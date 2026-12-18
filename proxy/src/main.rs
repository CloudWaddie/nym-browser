mod account;
mod fast;
mod mixnet;
mod options;

use anyhow::{Context, Result, ensure};
use serde_json::json;
use std::{env, io, path::PathBuf, time::Duration};
use tokio::time::timeout;
use tokio_util::sync::CancellationToken;
use zeroize::Zeroizing;

async fn run() -> Result<()> {
    nix::sys::prctl::set_pdeathsig(nix::sys::signal::Signal::SIGKILL)?;
    ensure!(nix::unistd::getppid().as_raw() > 1);
    let mode = env::args().nth(1).context("invalid")?;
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
    let account = timeout(Duration::from_secs(45), account::login(phrase.trim())).await??;
    drop(phrase);
    println!("{}", json!({"authenticated": true}));

    let cancel = CancellationToken::new();
    let sender = account
        .bandwidth(&mode, cancel.clone())
        .await
        .context("bandwidth")?;
    let route = async {
        if let Some(options) = profile {
            let token = nym_task::ShutdownToken::new_from_tokio_token(cancel.clone());
            mixnet::serve(sender, token, options)
                .await
                .context("gateway")
        } else {
            fast::serve(socket, sender, cancel.clone())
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
            "invalid" | "subscription" | "devices" | "bandwidth" | "gateway" | "tunnel"
            | "settings" => code.as_str(),
            _ => "unavailable",
        };
        println!("{}", json!({"error": safe}));
        std::process::exit(1);
    }
}
