import argparse
import gzip
import hashlib
import io
import json
import os
import stat
import subprocess
import tarfile
import unicodedata
import zipfile
from pathlib import Path, PureWindowsPath

if __package__:
    from . import update
else:
    import update

WINDOWS = "windows-x86_64"
MACOS = ("macos-x86_64", "macos-aarch64")
PLATFORMS = (*update.LINUX_PLATFORMS, WINDOWS, *MACOS)


def validate_link(path, bundle):
    target = path.readlink()
    if target.is_absolute() or "\\" in str(target) or ":" in str(target):
        raise ValueError(f"Expected a relative macOS symlink: {path}")
    current = path.parent
    for part in target.parts:
        current = (current / part).resolve(strict=True)
        if not current.is_relative_to(bundle):
            raise ValueError(f"Symlink escapes the bundle: {path}")


def extract_bundle(archive_path, destination, platform):
    if platform not in PLATFORMS:
        raise ValueError("Unsupported release platform")
    destination = Path(destination)
    destination.mkdir(parents=True)
    destination = destination.resolve()
    links = []

    def unsigned_member(member, directory):
        if platform in MACOS and member.issym():
            update.validate_member_name(member)
            path = destination / member.name
            if path.parent == destination or Path(member.linkname).is_absolute():
                raise ValueError("Invalid symlink location or target")
            path.parent.mkdir(parents=True, exist_ok=True)
            links.append((path, member.linkname))
            return None
        return update.safe_member(member, directory)

    source = (
        {"fileobj": archive_path}
        if hasattr(archive_path, "read")
        else {"name": archive_path}
    )
    with tarfile.open(mode="r:gz", **source) as archive:
        archive.extractall(destination, filter=unsigned_member)
    for path, target in links:
        path.symlink_to(target)
    for path, _ in links:
        validate_link(path, destination / "nym-browser")


def validate_source(bundle, platform):
    if platform not in PLATFORMS:
        raise ValueError("Unsupported release platform")
    native_paths = set()
    for path in bundle.rglob("*"):
        info = path.lstat()
        if "\\" in path.name or path.name.casefold() in (
            update.RELEASE,
            update.NATIVE_RELEASE,
        ):
            raise ValueError(f"Unexpected bundle entry: {path}")
        if platform not in update.LINUX_PLATFORMS:
            name = unicodedata.normalize(
                "NFD", path.relative_to(bundle).as_posix()
            ).casefold()
            if name in native_paths or name in (
                "update.py",
                update.PENDING,
                update.DOWNLOAD,
            ):
                raise ValueError(f"Unexpected or ambiguous native path: {path}")
            native_paths.add(name)
        if platform == WINDOWS and (
            ":" in path.name
            or path.name.endswith((" ", "."))
            or PureWindowsPath(path.name).is_reserved()
        ):
            raise ValueError(f"Invalid Windows archive path: {path}")
        if stat.S_ISDIR(info.st_mode):
            continue
        if info.st_nlink != 1:
            raise ValueError(f"Cannot package hard links: {path}")
        if platform in MACOS and stat.S_ISLNK(info.st_mode):
            validate_link(path, bundle)
        elif not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Cannot package links or special files: {path}")
    if platform in update.LINUX_PLATFORMS:
        update.validate_bundle(bundle)
        return
    if platform == WINDOWS:
        executables = ("nym-browser.exe", "Browser/nym-bin.exe")
    else:
        folder = "Nym Browser.app/Contents/MacOS"
        executables = (f"{folder}/nym-bin", f"{folder}/nym-browser")
    for name in executables:
        path = bundle / name
        if not path.is_file() or (platform in MACOS and not os.access(path, os.X_OK)):
            raise ValueError(f"Missing executable: {name}")


def clean_member(member):
    if not (member.isdir() or member.isfile() or member.issym()):
        raise ValueError(f"Cannot package hard links or special files: {member.name}")
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    if member.isdir() or member.issym():
        member.mtime = 0
    member.mode = 0o755 if member.isdir() or member.mode & 0o111 else 0o644
    return member


def write_archive(target, bundle, platform, release):
    contents = json.dumps(release).encode()
    if platform == WINDOWS:
        with zipfile.ZipFile(
            target, "x", zipfile.ZIP_DEFLATED, strict_timestamps=False
        ) as archive:
            archive.write(bundle, "nym-browser")
            for path in sorted(bundle.rglob("*")):
                archive.write(path, Path("nym-browser") / path.relative_to(bundle))
            archive.writestr(
                zipfile.ZipInfo(f"nym-browser/Browser/{update.NATIVE_RELEASE}"),
                contents,
            )
        return
    with (
        gzip.GzipFile(target, "wb", mtime=0) as stream,
        tarfile.open(fileobj=stream, mode="w") as archive,
    ):
        archive.add(bundle, arcname="nym-browser", filter=clean_member)
        name = update.NATIVE_RELEASE if platform in MACOS else update.RELEASE
        marker = tarfile.TarInfo(f"nym-browser/{name}")
        marker.size = len(contents)
        archive.addfile(marker, io.BytesIO(contents))


def package(
    bundle,
    key,
    version,
    output,
    previous=None,
    platform=update.PLATFORM,
    *,
    expected_digest=None,
):
    if not update.valid_version(version):
        raise ValueError("Expected a positive, JS-safe integer release version")
    bundle = bundle.resolve()
    key = key.resolve()
    output = output.resolve()
    validate_source(bundle, platform)
    if output.is_relative_to(bundle):
        raise ValueError("Use a clean, unsigned bundle and a separate output directory")
    if key.is_relative_to(bundle) or key.is_relative_to(
        Path(__file__).resolve().parents[1]
    ):
        raise ValueError("Keep the private key outside the checkout and bundle")
    if not key.is_file() or key.stat().st_nlink != 1 or key.stat().st_mode & 0o077:
        raise ValueError("Use a private key file with mode 0600 and no hard links")
    public = subprocess.check_output(
        ["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"]
    )
    if not public.startswith(update.ED25519) or len(public) != len(update.ED25519) + 32:
        raise ValueError("Expected an Ed25519 key")
    release = {"version": version, "key": public[len(update.ED25519) :].hex()}
    if platform != update.LEGACY_PLATFORM:
        release["platform"] = platform
    if previous is not None:
        latest = update.verified_manifest(
            previous, {"version": 1, "key": release["key"]}, update.LEGACY_PLATFORM
        )
        if version <= latest["version"]:
            raise ValueError("Release number must exceed the latest signed version")
    output.mkdir(parents=True)
    filename, name, signature = update.asset_names(platform)
    target = output / filename
    write_archive(target, bundle, platform, release)
    size = target.stat().st_size
    if size > update.MAX_SIZE:
        raise ValueError("Archive exceeds the updater size limit")
    with target.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected_digest is not None and digest != expected_digest:
        raise ValueError("Refusing to sign different bytes for an existing download")
    manifest = output / name
    manifest.write_text(
        json.dumps(
            {
                "platform": platform,
                "version": version,
                "size": size,
                "sha256": digest,
            }
        )
        + "\n"
    )
    subprocess.run(
        [
            "openssl",
            "pkeyutl",
            "-sign",
            "-rawin",
            "-inkey",
            key,
            "-in",
            manifest,
            "-out",
            output / signature,
        ],
        check=True,
    )
    update.verified_manifest(output, release, platform)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Sign a clean Nym Browser release")
    parser.add_argument("--platform", choices=PLATFORMS, default=update.PLATFORM)
    parser.add_argument("--bundle", type=Path, default=Path("dist/nym-browser"))
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--previous",
        type=Path,
        help="Verify the last signed Linux x86-64 manifest before signing",
    )
    args = parser.parse_args()
    package(
        args.bundle,
        args.key,
        args.version,
        args.output,
        args.previous,
        args.platform,
    )
