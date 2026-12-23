import io
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def host():
    cpu = {"amd64": "x86_64", "arm64": "aarch64"}.get(
        platform.machine().lower(), platform.machine().lower()
    )
    system = {"linux": "linux", "darwin": "macos", "win32": "windows"}[sys.platform]
    if cpu not in ("x86_64", "aarch64") or (system == "windows" and cpu != "x86_64"):
        raise ValueError(f"Unsupported platform: {system}-{cpu}")
    return f"{system}-{cpu}"


def unpack(target, download, name):
    if name.startswith("linux-"):
        asset = "engine" if name == "linux-x86_64" else "engine-linux-aarch64"
        with tarfile.open(download(asset)) as archive:
            archive.extractall(target, filter="data")
        bundle = target / "mullvad-browser"
        return bundle, bundle / "Browser"
    bundle = target / "nym-browser"
    bundle.mkdir()
    if name == "windows-x86_64":
        subprocess.run(
            ["7z", "x", "-ssc", "-y", download("engine-windows-x86_64"), "Browser/*"],
            cwd=bundle,
            check=True,
        )
        return bundle, bundle / "Browser"
    image = download("engine-macos")
    mount = target / "mount"
    subprocess.run(
        ["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, image],
        check=True,
    )
    app = bundle / "Nym Browser.app"
    try:
        shutil.copytree(mount / "Mullvad Browser.app", app, symlinks=True)
    finally:
        subprocess.run(["hdiutil", "detach", mount], check=True)
    return bundle, app / "Contents/Resources"


def freeze_route(app, proxy, work):
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--console",
            "--collect-data",
            "certifi",
            "--hidden-import",
            "_cffi_backend",
            "--paths",
            ROOT,
            "--name",
            "nym-route",
            "--distpath",
            app / "network",
            "--workpath",
            work / "pyi",
            "--specpath",
            work,
            ROOT / "network/route.py",
        ],
        check=True,
    )
    shutil.copy(proxy, app / "network/nym-route")


def launcher(path):
    subprocess.run(
        ["rustc", "--edition=2024", "-O", ROOT / "desktop/launcher.rs", "-o", path],
        check=True,
    )


def windows(bundle, app, icon):
    from PyInstaller.utils.win32.icon import CopyIcons_FromIco

    for filename in (
        "postupdate.exe",
        "updater.exe",
        "update-settings.ini",
        "mullvadbrowser.VisualElementsManifest.xml",
    ):
        (app / filename).unlink()
    shutil.rmtree(app / "browser/VisualElements")
    binary = app / "nym-bin.exe"
    (app / "mullvadbrowser.exe").rename(binary)
    exe = bundle / "nym-browser.exe"
    launcher(exe)
    ico = bundle.parent / "nym.ico"
    ico.write_bytes(icon)
    for target in (exe, binary):
        CopyIcons_FromIco(str(target), [str(ico)])


def macos(app, icon):
    from PIL import Image

    contents = app.parent
    binary = contents / "MacOS"
    shutil.rmtree(binary / "updater.app")
    (binary / "mullvadbrowser").rename(binary / "nym-bin")
    launcher(binary / "nym-browser")
    (contents / "CodeResources").unlink(missing_ok=True)
    info = contents / "Info.plist"
    meta = plistlib.loads(info.read_bytes())
    for key, value in meta.items():
        if isinstance(value, str) and key != "NSHumanReadableCopyright":
            meta[key] = value.replace("Mullvad Browser", "Nym Browser")
    meta.update(
        CFBundleExecutable="nym-browser",
        CFBundleIdentifier="io.github.cloudwaddie.nym-browser",
        CFBundleSignature="????",
    )
    info.write_bytes(plistlib.dumps(meta))
    strings = app / "en.lproj/InfoPlist.strings"
    strings.write_text(
        strings.read_text(encoding="utf-16").replace("Mullvad Browser", "Nym Browser"),
        encoding="utf-16",
    )
    with Image.open(io.BytesIO(icon)) as image:
        image.save(app / "firefox.icns", format="ICNS")
    shutil.copyfile(app / "firefox.icns", app / "document.icns")
    subprocess.run(
        ["codesign", "--force", "--deep", "--sign", "-", contents.parent], check=True
    )
    subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", contents.parent], check=True
    )


def install(bundle, app, proxy, name, icons):
    if name.startswith("linux-"):
        for filename in (
            "execdesktop",
            "icons/updater.png",
            "update-settings.ini",
            "updater",
            "start-mullvad-browser",
            "start-mullvad-browser.desktop",
            "mullvadbrowser",
        ):
            (app / filename).unlink()
        (bundle / "start-mullvad-browser.desktop").unlink()
        (app / "mullvadbrowser.real").rename(app / "nym-bin")
        network = app / "network"
        shutil.copytree(
            ROOT / "network",
            network,
            ignore=shutil.ignore_patterns("__pycache__", "update_fetch.py"),
        )
        shutil.copy(proxy, network)
        for source in (ROOT / "updates/update.py", ROOT / "nym-browser"):
            shutil.copy(source, bundle)
            (bundle / source.name).chmod(0o755)
    else:
        freeze_route(app, proxy, bundle.parent)
        if name == "windows-x86_64":
            windows(bundle, app, icons["document.ico"])
        else:
            macos(app, icons["about-logo@2x.png"])
