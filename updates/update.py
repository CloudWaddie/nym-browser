#!/usr/bin/python3 -I
import ctypes
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

if sys.platform == "linux":
    import fcntl

ROOT = Path(__file__).resolve().parent
BASE = "https://github.com/CloudWaddie/nym-browser/releases/latest/download/"
LEGACY_PLATFORM = "linux-x86_64"
LINUX_PLATFORMS = (LEGACY_PLATFORM, "linux-aarch64")
RELEASE = "release.json"
NATIVE_RELEASE = "nym-release.json"
PREVIOUS = ".nym-previous-stable"
PENDING = ".nym-update"
DOWNLOAD = ".nym-download"
MAX_SIZE = 1024**3
ED25519 = bytes.fromhex("302a300506032b6570032100")
CURL = "/usr/bin/curl"


def linux_platform():
    if sys.platform == "linux":
        host = os.uname()
        platform = f"linux-{host.machine}"
        if host.sysname == "Linux" and platform in LINUX_PLATFORMS:
            return platform
    return None


def asset_names(platform):
    extension = "zip" if platform == "windows-x86_64" else "tar.gz"
    manifest = (
        "manifest.json" if platform == LEGACY_PLATFORM else f"manifest-{platform}.json"
    )
    return f"nym-browser-{platform}.{extension}", manifest, manifest + ".sig"


PLATFORM = linux_platform() or LEGACY_PLATFORM
ARCHIVE, MANIFEST, SIGNATURE = asset_names(PLATFORM)


def valid_version(version):
    return type(version) is int and 0 < version < 2**53


def validate_bundle(root):
    for name in ("nym-browser", "update.py", "Browser/nym-bin"):
        path = root / name
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"Missing executable: {name}")
    for name in ("Browser/updater", PENDING, DOWNLOAD):
        if (root / name).exists():
            raise ValueError(f"Unexpected bundle entry: {name}")


def proxy_url(uri):
    if not re.fullmatch(r"file:///tmp/nym-[a-zA-Z0-9_-]{1,64}/socks", uri):
        raise ValueError("Invalid Nym route")
    path = Path(uri.removeprefix("file://"))
    folder = path.parent.lstat()
    if (
        folder.st_uid != os.getuid()
        or folder.st_mode != stat.S_IFDIR | 0o700
        or not stat.S_ISSOCK(path.lstat().st_mode)
    ):
        raise ValueError("Not a private Nym socket")
    features = subprocess.check_output([CURL, "--disable", "--version"], env={})
    version = re.match(rb"curl (\d+)\.(\d+)\.", features)
    if (
        not version
        or tuple(map(int, version.groups())) < (8, 4)
        or b"UnixSockets" not in features.split()
    ):
        raise ValueError("Requires curl 8.4+ with Unix sockets")
    return f"socks5h://localhost{path}"


def fetch(proxy, target, limit):
    subprocess.run(
        [
            CURL,
            "--disable",
            "--silent",
            "--fail",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--noproxy",
            "",
            "--proxy",
            proxy,
            "--connect-timeout",
            "30",
            "--max-time",
            "3600" if limit > 4096 else "90",
            "--max-filesize",
            str(limit),
            "--output",
            target,
            BASE + target.name,
        ],
        check=True,
        env={},
    )
    if target.stat().st_size > limit:
        raise ValueError("Oversized download")


def openssl_verify(manifest, signature, key):
    subprocess.run(
        [
            "/usr/bin/openssl",
            "pkeyutl",
            "-verify",
            "-rawin",
            "-pubin",
            "-keyform",
            "DER",
            "-inkey",
            "/dev/stdin",
            "-in",
            manifest,
            "-sigfile",
            signature,
        ],
        input=ED25519 + key,
        check=True,
        stdout=subprocess.DEVNULL,
        env={},
    )


def verified_manifest(directory, release, platform=PLATFORM):
    _, name, sig = asset_names(platform)
    manifest = directory / name
    signature = directory / sig
    if manifest.stat().st_size > 4096 or signature.stat().st_size != 64:
        raise ValueError("Invalid metadata size")
    key = bytes.fromhex(release["key"])
    contents = manifest.read_bytes()
    if sys.platform in ("win32", "darwin"):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(key).verify(signature.read_bytes(), contents)
    else:
        openssl_verify(manifest, signature, key)
    data = json.loads(contents)
    if (
        data["platform"] != platform
        or not valid_version(data["version"])
        or data["version"] < release["version"]
        or type(data["size"]) is not int
        or not 0 < data["size"] <= MAX_SIZE
        or not re.fullmatch("[a-f0-9]{64}", data["sha256"])
    ):
        raise ValueError("Invalid or older release")
    return data


def verify_archive(stream, data):
    if (
        os.fstat(stream.fileno()).st_size != data["size"]
        or hashlib.file_digest(stream, "sha256").hexdigest() != data["sha256"]
    ):
        raise ValueError("Archive mismatch")
    stream.seek(0)


def validate_member_name(member):
    parts = Path(member.name).parts
    if parts[:1] != ("nym-browser",) or ".." in parts or "\\" in member.name:
        raise ValueError("Unsafe archive path")


def safe_member(member, destination):
    validate_member_name(member)
    if not (member.isfile() or member.isdir()):
        raise ValueError("Unsafe archive entry")
    return tarfile.data_filter(member, destination)


def exchange(root, new):
    libc = ctypes.CDLL(None, use_errno=True)
    at_fdcwd, rename_exchange = -100, 2
    if libc.renameat2(at_fdcwd, bytes(root), at_fdcwd, bytes(new), rename_exchange):
        raise OSError(ctypes.get_errno(), "Cannot exchange browser directories")


def install(root, pending, release, data):
    filename, _, _ = asset_names(data["platform"])
    with TemporaryDirectory(dir=root.parent, ignore_cleanup_errors=True) as tmp:
        with (pending / filename).open("rb") as stream:
            verify_archive(stream, data)
            with tarfile.open(fileobj=stream, mode="r:gz") as archive:
                archive.extractall(tmp, filter=safe_member)
        new = Path(tmp) / "nym-browser"
        validate_bundle(new)
        if json.loads((new / RELEASE).read_bytes()) != {
            **release,
            "version": data["version"],
        }:
            raise ValueError("Wrong release key or version")
        exchange(root, new)


def update(root, action, uri=None):
    platform = linux_platform()
    if not platform or not (root / RELEASE).is_file():
        return {"status": "unsupported"}
    info = root.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Not a private installation")
    with (root / RELEASE).open("rb") as marker:
        fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release = json.load(marker)
        if not valid_version(release["version"]) or not re.fullmatch(
            "[a-f0-9]{64}", release["key"]
        ):
            raise ValueError("Invalid installed release")
        if release.get("platform", LEGACY_PLATFORM) != platform:
            return {"status": "unsupported"}
        return run(
            root, action, release, platform, lambda: proxy_url(uri), fetch, install
        )


def run(root, action, release, platform, route, download_file, apply):
    pending = root / PENDING
    download = root / DOWNLOAD
    if download.exists():
        shutil.rmtree(download)
    if pending.exists():
        try:
            data = verified_manifest(pending, release, platform)
            version = data["version"]
            if version == release["version"]:
                raise ValueError("Release already installed")
            if action != "apply":
                return {"status": "staged", "version": version}
            apply(root, pending, release, data)
            return {"status": "applied", "version": version}
        except Exception:
            shutil.rmtree(pending, ignore_errors=True)
            raise
    if action == "apply":
        return {"status": "current", "version": release["version"]}
    proxy = route()
    archive, manifest, signature = asset_names(platform)
    download.mkdir(mode=0o700)
    try:
        download_file(proxy, download / manifest, 4096)
        download_file(proxy, download / signature, 64)
        previous = root / PREVIOUS
        floor = release
        if action == "check" and previous.is_file():
            floor = {**release, "version": int(previous.read_text())}
        data = verified_manifest(download, floor, platform)
        version = data["version"]
        if version < release["version"]:
            if version != floor["version"]:
                raise ValueError("Unexpected older release")
            return {"status": "current", "version": release["version"]}
        previous.unlink(missing_ok=True)
        if version == release["version"]:
            return {"status": "current", "version": version}
        if action != "stage":
            return {"status": "available", "version": version}
        download_file(proxy, download / archive, data["size"])
        with (download / archive).open("rb") as stream:
            verify_archive(stream, data)
        download.rename(pending)
        return {"status": "staged", "version": version}
    finally:
        shutil.rmtree(download, ignore_errors=True)


def main(args):
    os.umask(0o077)
    if args != ["apply"] and not (len(args) == 2 and args[0] in ("check", "stage")):
        sys.exit("Usage: update.py apply | (check|stage) file:///tmp/nym-.../socks")
    if args[0] != "apply":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        result = update(ROOT, *args)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        EOFError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ):
        print(json.dumps({"status": "error"}))
        return 1
    print(json.dumps(result))
    return 10 if result["status"] == "applied" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
