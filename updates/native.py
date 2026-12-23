import ctypes
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from updates import release, update

APP = "Nym Browser.app"
NEXT = ".nym-next"


def installation():
    exe = Path(sys.executable).resolve()
    if sys.platform == "win32":
        return exe.parents[2], release.WINDOWS
    cpu = {"arm64": "aarch64", "x86_64": "x86_64"}[platform.machine()]
    return exe.parents[5], f"macos-{cpu}"


def check_mac_root(root):
    allowed = {
        APP,
        ".DS_Store",
        "LICENSE",
        "README.md",
        "upstream.json",
        update.NATIVE_RELEASE,
        update.PREVIOUS,
        update.DOWNLOAD,
        update.PENDING,
    }
    if "AppTranslocation" in root.parts or not os.access(root.parent, os.W_OK):
        raise ValueError("Move the whole folder to a writable location")
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o022:
        raise ValueError("Expected a private installation")
    folders = {APP, update.DOWNLOAD, update.PENDING}
    if any(
        p.name not in allowed or p.is_symlink() or p.is_dir() != (p.name in folders)
        for p in root.iterdir()
    ):
        raise ValueError("Expected a dedicated browser folder")


def check_marker(new, current, version):
    marker = json.loads((new / update.NATIVE_RELEASE).read_bytes())
    if not update.valid_version(marker["version"]) or marker != {
        **current,
        "version": version,
    }:
        raise ValueError("Wrong release key, platform or version")


def extract_windows(stream, destination):
    with zipfile.ZipFile(stream) as archive:
        for entry in archive.infolist():
            name = entry.orig_filename
            parts = name.rstrip("/").split("/")
            if (
                parts[0] != "nym-browser"
                or "\\" in name
                or "\0" in name
                or any(
                    not part
                    or part.endswith((" ", "."))
                    or PureWindowsPath(part).is_reserved()
                    or re.search(r'[<>:"|?*\x00-\x1f]', part)
                    for part in parts
                )
                or stat.S_IFMT(entry.external_attr >> 16)
                not in (0, stat.S_IFREG, stat.S_IFDIR)
            ):
                raise ValueError("Unsafe Windows archive entry")
            path = destination.joinpath(*parts)
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
    return destination / "nym-browser/Browser"


def prepare_windows(root, stream, current, version):
    next_browser = root.parent / NEXT
    if next_browser.exists():
        shutil.rmtree(next_browser)
    with TemporaryDirectory(dir=root.parent) as tmp:
        new = extract_windows(stream, Path(tmp))
        check_marker(new, current, version)
        for name in (
            "nym-bin.exe",
            "network/nym-route/nym-route.exe",
            "browser/application.ini",
        ):
            if not (new / name).is_file():
                raise ValueError("Missing Windows browser component")
        if (new / "updater.exe").exists():
            raise ValueError("Unexpected upstream updater")
        new.rename(next_browser)


def swap_mac(root, stream, current, version):
    with TemporaryDirectory(dir=root.parent, ignore_cleanup_errors=True) as tmp:
        release.extract_bundle(stream, Path(tmp) / "dist", current["platform"])
        new = Path(tmp) / "dist/nym-browser"
        check_marker(new, current, version)
        check_mac_root(new)
        binary = new / APP / "Contents/MacOS"
        for name in (
            "nym-bin",
            "nym-browser",
            "../Resources/network/nym-route/nym-route",
        ):
            if not (binary / name).is_file() or not os.access(binary / name, os.X_OK):
                raise ValueError("Missing Mac browser component")
        if (binary / "updater.app").exists():
            raise ValueError("Unexpected upstream updater")
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", new / APP],
            check=True,
            env={},
            capture_output=True,
        )
        quarantined = False
        for relative in (".", APP):
            attr = "com.apple.quarantine"
            tool = "/usr/bin/xattr"
            names = subprocess.check_output([tool, root / relative], env={})
            if attr.encode() in names.splitlines():
                quarantined = True
                value = subprocess.check_output(
                    [tool, "-px", attr, root / relative], env={}
                )
                subprocess.run(
                    [tool, "-wx", attr, b"".join(value.split()), new / relative],
                    env={},
                    check=True,
                    capture_output=True,
                )
        if quarantined:
            subprocess.run(
                ["/usr/sbin/spctl", "--assess", "--type", "execute", new / APP],
                env={},
                check=True,
                capture_output=True,
            )
        check_mac_root(root)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(bytes(root), bytes(new), 2):
            raise OSError(ctypes.get_errno(), "Cannot exchange browser folders")


def install(root, pending, current, data):
    archive = update.asset_names(current["platform"])[0]
    with (pending / archive).open("rb") as stream:
        update.verify_archive(stream, data)
        if current["platform"] == release.WINDOWS:
            prepare_windows(root, stream, current, data["version"])
        else:
            swap_mac(root, stream, current, data["version"])


def run(root, target, args, fetch):
    marker = root / update.NATIVE_RELEASE
    if not marker.is_file() or marker.is_symlink() or not os.access(root, os.W_OK):
        return {"status": "unsupported"}
    if target in release.MACOS:
        try:
            check_mac_root(root)
        except ValueError:
            return {"status": "unsupported"}
    with marker.open("r+b") as file:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = json.load(file)
        if current["platform"] != target or not update.valid_version(
            current["version"]
        ):
            raise ValueError("Invalid installed release")
        if not re.fullmatch("[a-f0-9]{64}", current["key"]):
            raise ValueError("Invalid release key")
        return update.run(
            root,
            args[0],
            current,
            target,
            lambda: (args[1], int(args[2])),
            fetch,
            install,
        )


def main(args, fetch):
    from cryptography.exceptions import InvalidSignature

    if args != ["apply"] and not (len(args) == 3 and args[0] in ("check", "stage")):
        return 2
    try:
        result = run(*installation(), args, fetch)
    except (
        OSError,
        EOFError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
        InvalidSignature,
        tarfile.TarError,
        zipfile.BadZipFile,
    ):
        print(json.dumps({"status": "error"}))
        return 1
    print(json.dumps(result))
    return 10 if result["status"] == "applied" else 0
