#![cfg_attr(windows, windows_subsystem = "windows")]

use std::{env, fs, io, path::PathBuf, process::Command};

fn main() -> io::Result<()> {
    let install = env::current_exe()?.parent().unwrap().to_owned();
    #[cfg(windows)]
    let (engine, resources, profile) = {
        let app = install.join("Browser");
        let data = env::var_os("LOCALAPPDATA").ok_or(io::ErrorKind::NotFound)?;
        (
            app.join("nym-bin.exe"),
            app,
            PathBuf::from(data).join("NymBrowser/profile"),
        )
    };
    #[cfg(target_os = "macos")]
    let (engine, resources, profile) = {
        let home = env::var_os("HOME").ok_or(io::ErrorKind::NotFound)?;
        (
            install.join("nym-bin"),
            install.parent().unwrap().join("Resources"),
            PathBuf::from(home).join("Library/Application Support/NymBrowser/profile"),
        )
    };
    fs::create_dir_all(&profile)?;
    let mut child = Command::new(engine);
    child
        .arg("-app")
        .arg(resources.join("browser/application.ini"))
        .arg("-no-remote")
        .arg("-profile")
        .arg(profile)
        .args(env::args_os().skip(1));
    #[cfg(windows)]
    std::process::exit(child.status()?.code().unwrap_or(1));
    #[cfg(target_os = "macos")]
    {
        use std::os::unix::process::CommandExt;
        Err(child.exec())
    }
}
