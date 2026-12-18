import argparse
import hashlib
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

from update import (
    ARCHIVE,
    ED25519,
    MANIFEST,
    MAX_SIZE,
    PLATFORM,
    RELEASE,
    SIGNATURE,
    valid_version,
    validate_bundle,
    verified_manifest,
)


def clean_member(member):
    if not (member.isdir() or member.isfile()):
        raise ValueError(f"Cannot package links or special files: {member.name}")
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    member.mode = 0o755 if member.isdir() or member.mode & 0o111 else 0o644
    return member


def package(bundle, key, version, output, previous=None):
    if not valid_version(version):
        raise ValueError("Expected a positive, JS-safe integer release version")
    validate_bundle(bundle)
    if (bundle / RELEASE).exists() or output.is_relative_to(bundle):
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
    if not public.startswith(ED25519) or len(public) != len(ED25519) + 32:
        raise ValueError("Expected an Ed25519 key")
    release = {"version": version, "key": public[len(ED25519) :].hex()}
    if previous is not None:
        latest = verified_manifest(previous, {"version": 1, "key": release["key"]})
        if version <= latest["version"]:
            raise ValueError("Release number must exceed the latest signed version")
    output.mkdir(parents=True)
    target = output / ARCHIVE
    with tarfile.open(target, "w:gz") as archive:
        archive.add(bundle, arcname="nym-browser", filter=clean_member)
        marker = tarfile.TarInfo(f"nym-browser/{RELEASE}")
        contents = json.dumps(release).encode()
        marker.size = len(contents)
        archive.addfile(marker, io.BytesIO(contents))
    size = target.stat().st_size
    if size > MAX_SIZE:
        raise ValueError("Archive exceeds the updater size limit")
    with target.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest = output / MANIFEST
    manifest.write_text(
        json.dumps(
            {
                "platform": PLATFORM,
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
            output / SIGNATURE,
        ],
        check=True,
    )
    verified_manifest(output, release)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Sign a clean Nym Browser release")
    parser.add_argument("--bundle", type=Path, default=Path("dist/nym-browser"))
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--previous", type=Path, help="Verify the last signed manifest before signing"
    )
    args = parser.parse_args()
    package(
        args.bundle.resolve(),
        args.key.resolve(),
        args.version,
        args.output.resolve(),
        args.previous,
    )
