#![cfg_attr(windows, windows_subsystem = "windows")]

use std::{
    env, fs, io,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::Duration,
};

fn apply(helper: &Path) -> bool {
    let mut command = Command::new(helper);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .args(["update", "apply"])
        .status()
        .is_ok_and(|s| s.code() == Some(10))
}

fn lock(file: &fs::File, restarting: bool) -> io::Result<()> {
    for _ in 0..if restarting { 600 } else { 1 } {
        match file.try_lock() {
            Ok(()) => return Ok(()),
            Err(fs::TryLockError::WouldBlock) => thread::sleep(Duration::from_millis(100)),
            Err(fs::TryLockError::Error(e)) => return Err(e),
        }
    }
    Err(io::ErrorKind::WouldBlock.into())
}

#[cfg(windows)]
fn replace(install: &Path) -> io::Result<bool> {
    let browser = install.join("Browser");
    let old = install.join(".nym-backup");
    if !browser.exists() && old.join("nym-release.json").is_file() {
        fs::rename(&old, &browser)?;
    }
    if !browser.join("nym-release.json").is_file() {
        return Ok(false);
    }
    if old.join("nym-release.json").is_file() {
        let _ = fs::remove_dir_all(&old);
    }
    if old.exists()
        || !browser.join(".nym-update").is_dir()
        || !apply(&browser.join("network/nym-route/nym-route.exe"))
    {
        return Ok(false);
    }
    for _ in 0..50 {
        if fs::rename(&browser, &old).is_ok() {
            if fs::rename(install.join(".nym-next"), &browser).is_ok() {
                return Ok(true);
            }
            fs::rename(old, browser)?;
            break;
        }
        thread::sleep(Duration::from_millis(100));
    }
    Ok(false)
}

fn main() -> io::Result<()> {
    let install = env::current_exe()?.parent().unwrap().to_owned();
    let restarting = env::args_os().nth(1).is_some_and(|s| s == "--nym-restart");
    let args: Vec<_> = env::args_os()
        .skip(if restarting { 2 } else { 1 })
        .collect();
    #[cfg(windows)]
    let guard;
    #[cfg(windows)]
    let replaced;
    let mut failed = false;
    #[cfg(windows)]
    let (engine, resources, profile) = {
        let app = install.join("Browser");
        let pending = app.join(".nym-update").is_dir();
        replaced = if app.join("nym-release.json").is_file() || !app.exists() {
            guard = fs::File::options()
                .read(true)
                .write(true)
                .create(true)
                .truncate(false)
                .open(install.join(".nym-running"));
            if let Ok(file) = &guard {
                lock(file, restarting)?;
                replace(&install)?
            } else {
                false
            }
        } else {
            false
        };
        if pending && !replaced {
            failed = true;
        }
        let data = env::var_os("LOCALAPPDATA").ok_or(io::ErrorKind::NotFound)?;
        (
            app.join("nym-bin.exe"),
            app,
            PathBuf::from(data).join("NymBrowser/profile"),
        )
    };
    #[cfg(target_os = "macos")]
    let guard;
    #[cfg(target_os = "macos")]
    let (engine, resources, profile) = {
        use std::os::unix::{io::AsRawFd, process::CommandExt};
        unsafe extern "C" {
            fn fcntl(fd: i32, cmd: i32, ...) -> i32;
        }
        let root = install.ancestors().nth(3).ok_or(io::ErrorKind::NotFound)?;
        if root.join("nym-release.json").is_file() {
            guard = fs::File::open(root)?;
            lock(&guard, restarting)?;
            let helper = install
                .parent()
                .unwrap()
                .join("Resources/network/nym-route/nym-route");
            if root.join(".nym-update").is_dir() {
                if apply(&helper) {
                    return Err(Command::new(install.join("nym-browser")).args(args).exec());
                }
                failed = true;
            }
            const F_SETFD: i32 = 2;
            if unsafe { fcntl(guard.as_raw_fd(), F_SETFD, 0) } < 0 {
                return Err(io::Error::last_os_error());
            }
        }
        let home = env::var_os("HOME").ok_or(io::ErrorKind::NotFound)?;
        (
            install.join("nym-bin"),
            install.parent().unwrap().join("Resources"),
            PathBuf::from(home).join("Library/Application Support/NymBrowser/profile"),
        )
    };
    fs::create_dir_all(&profile)?;
    let mut child = Command::new(engine);
    child.env("NYM_UPDATE_FAILED", if failed { "1" } else { "0" });
    child
        .arg("-app")
        .arg(resources.join("browser/application.ini"))
        .arg("-no-remote")
        .arg("-profile")
        .arg(profile)
        .args(args);
    #[cfg(windows)]
    {
        let mut process = match child.spawn() {
            Ok(process) => process,
            Err(_) if replaced => {
                fs::rename(&resources, install.join(".nym-next"))?;
                fs::rename(install.join(".nym-backup"), &resources)?;
                child.env("NYM_UPDATE_FAILED", "1");
                child.spawn()?
            }
            Err(e) => return Err(e),
        };
        let code = process.wait()?.code().unwrap_or(1);
        if replaced && code == 0 {
            let _ = fs::remove_dir_all(install.join(".nym-backup"));
        }
        std::process::exit(code);
    }
    #[cfg(target_os = "macos")]
    {
        use std::os::unix::process::CommandExt;
        Err(child.exec())
    }
}
