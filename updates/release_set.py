import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from updates.release import PLATFORMS, extract_bundle, package
from updates.update import asset_names


def sign_all(builds, version, key, output, previous=None):
    output.mkdir()
    for platform in PLATFORMS:
        print(f"Checking and signing {platform}", flush=True)
        with TemporaryDirectory(dir=output.parent) as tmp:
            stage = Path(tmp)
            extract_bundle(
                builds / f"unsigned-{platform}.tar.gz", stage / "dist", platform
            )
            package(
                stage / "dist/nym-browser",
                key,
                version,
                stage / "signed",
                previous,
                platform,
            )
            for asset in asset_names(platform):
                (stage / "signed" / asset).rename(output / asset)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Sign all desktop release assets")
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    sign_all(Path("builds"), args.version, args.key, Path("release"), args.previous)
