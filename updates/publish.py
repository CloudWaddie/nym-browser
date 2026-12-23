import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from updates import release, update

REPO = "repos/{owner}/{repo}"
EXPECTED = {name for p in release.PLATFORMS for name in update.asset_names(p)}


def gh(*args):
    return subprocess.check_output(["gh", *args])


def api(path, *args):
    return json.loads(gh("api", f"{REPO}/{path}", *args))


def pages(path):
    return [item for page in api(path, "--paginate", "--slurp") for item in page]


def check_asset(asset, size, digest):
    if (
        asset["state"] != "uploaded"
        or asset["size"] != size
        or asset["digest"] != f"sha256:{digest}"
    ):
        raise ValueError(f"Unexpected release asset: {asset['name']}")


def metadata(assets, directory, platform):
    for name in update.asset_names(platform)[1:]:
        asset = assets[name]
        if not 0 < asset["size"] <= 4096:
            raise ValueError(f"Invalid metadata size: {name}")
        data = gh(
            "api",
            f"{REPO}/releases/assets/{asset['id']}",
            "-H",
            "Accept: application/octet-stream",
        )
        check_asset(asset, len(data), hashlib.sha256(data).hexdigest())
        (directory / name).write_bytes(data)


def verify_set(assets, version, key):
    with TemporaryDirectory() as tmp:
        for platform in release.PLATFORMS:
            metadata(assets, Path(tmp), platform)
            manifest = update.verified_manifest(
                Path(tmp), {"version": version, "key": key}, platform
            )
            if manifest["version"] != version:
                raise ValueError("Wrong signed release version")
            archive = update.asset_names(platform)[0]
            check_asset(assets[archive], manifest["size"], manifest["sha256"])


class Publisher:
    def __init__(self):
        self.version = int(os.environ["VERSION"])
        self.platform = os.environ["PLATFORM"]
        if (
            not update.valid_version(self.version)
            or self.platform not in release.PLATFORMS
        ):
            raise ValueError("Invalid version or platform")
        self.tag = f"v{self.version}"
        self.sha = os.environ["GITHUB_SHA"]
        self.title = f"Nym Browser {self.version}"
        self.marker = f"<!-- nym-release-run:{os.environ['GITHUB_RUN_ID']} -->"
        self.names = update.asset_names(self.platform)

    def inspect(self):
        head = api(f"git/ref/heads/{os.environ['GITHUB_REF_NAME']}")
        if head["object"]["sha"] != self.sha:
            raise ValueError("Default branch changed; start a new release run")
        tags = {
            ref["ref"].removeprefix("refs/tags/"): ref["object"]
            for ref in pages("git/matching-refs/tags/v")
        }
        releases = pages("releases")
        for tag in set(tags) | {r["tag_name"] for r in releases}:
            if re.fullmatch(r"v[1-9][0-9]*", tag) and int(tag[1:]) > self.version:
                raise ValueError(f"Choose a version newer than {tag}")
        matches = [r for r in releases if r["tag_name"] == self.tag]
        current = None
        if matches or self.tag in tags:
            ref = tags.get(self.tag, {})
            if (
                len(matches) != 1
                or ref.get("type") != "commit"
                or ref["sha"] != self.sha
                or matches[0]["target_commitish"] != self.sha
                or matches[0]["draft"]
                or not matches[0]["prerelease"]
                or matches[0].get("immutable")
                or not (matches[0]["body"] or "").startswith(self.marker)
            ):
                raise ValueError(
                    "Not this run's mutable prerelease at the tested commit"
                )
            current = matches[0]
        stable = None
        if any(not r["draft"] and not r["prerelease"] for r in releases):
            stable = api("releases/latest")
            if stable["draft"] or stable["prerelease"]:
                raise ValueError("Expected a stable previous release")
        return current, stable

    def prepare(self):
        current, stable = self.inspect()
        if current:
            assets = self.assets(current)
            if assets.keys() & set(self.names):
                archive = assets[self.names[0]]
                if archive["state"] != "uploaded" or not archive["digest"]:
                    raise ValueError("Incomplete upload; use a new version")
                Path("expected").write_text(archive["digest"].removeprefix("sha256:"))
        if stable:
            Path("previous").mkdir()
            metadata(
                {a["name"]: a for a in stable["assets"]},
                Path("previous"),
                update.LEGACY_PLATFORM,
            )

    def sign(self, key):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "dist"
            release.extract_bundle(
                Path("builds") / f"unsigned-{self.platform}.tar.gz", dest, self.platform
            )
            previous = Path("previous")
            expected = Path("expected")
            if previous.exists():
                manifest = json.loads((previous / "manifest.json").read_bytes())
                root = dest / "nym-browser"
                if self.platform == release.WINDOWS:
                    root /= "Browser"
                path = root / update.PREVIOUS
                with path.open("x") as marker:
                    marker.write(str(manifest["version"]))
                os.utime(path, (0, 0))
            release.package(
                dest / "nym-browser",
                key,
                self.version,
                Path("release"),
                previous if previous.exists() else None,
                self.platform,
                expected_digest=expected.read_text() if expected.exists() else None,
            )

    def create(self):
        repo = os.environ["GITHUB_REPOSITORY"]
        url = f"https://github.com/{repo}/blob/{self.sha}/docs/updates.md#first-installation"
        gh(
            "release",
            "create",
            self.tag,
            "--target",
            self.sha,
            "--prerelease",
            "--latest=false",
            "--title",
            self.title + " (in progress)",
            "--generate-notes",
            "--notes",
            f"{self.marker}\n\n[Verify the archive, manifest and signature]({url}) "
            "for your platform before installing. Wait for all three files.",
        )

    def assets(self, current):
        assets = pages(f"releases/{current['id']}/assets")
        indexed = {
            a["name"]: {k: a[k] for k in ("id", "name", "size", "digest", "state")}
            for a in assets
        }
        if len(indexed) != len(assets) or indexed.keys() - EXPECTED:
            raise ValueError("Unexpected or duplicate assets")
        return indexed

    def checked_release(self):
        current, stable = self.inspect()
        previous = Path("previous")
        if bool(stable) != previous.exists():
            raise ValueError("Latest changed during signing")
        if stable:
            remote = {a["name"]: a for a in stable["assets"]}
            for name in update.asset_names(update.LEGACY_PLATFORM)[1:]:
                data = (previous / name).read_bytes()
                check_asset(remote[name], len(data), hashlib.sha256(data).hexdigest())
        return current

    def upload(self):
        current = self.checked_release()
        if not current:
            self.create()
            current = self.checked_release()
        assets = self.assets(current)
        local = {}
        for name in self.names:
            path = Path("release") / name
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            local[name] = path.stat().st_size, digest
            if name in assets:
                check_asset(assets[name], *local[name])
        for name in self.names:
            if name not in assets:
                gh("release", "upload", self.tag, Path("release") / name)
        assets = self.assets(current)
        for name in self.names:
            check_asset(assets[name], *local[name])
        if assets.keys() != EXPECTED:
            print(f"{self.tag} in progress: {len(assets)} of {len(EXPECTED)} files")
            return
        key = Path("public.der").read_bytes().removeprefix(update.ED25519).hex()
        verify_set(assets, self.version, key)
        latest = self.checked_release()
        if latest["id"] != current["id"] or self.assets(latest) != assets:
            raise ValueError("Prerelease changed during verification")
        api(
            f"releases/{current['id']}",
            "-X",
            "PATCH",
            "-F",
            "prerelease=false",
            "-f",
            "make_latest=true",
            "-f",
            f"name={self.title}",
        )


if __name__ == "__main__":
    os.umask(0o077)
    publisher = Publisher()
    if sys.argv[1:] == ["prepare"]:
        publisher.prepare()
    elif sys.argv[1:2] == ["sign"]:
        publisher.sign(Path(sys.argv[2]))
    elif sys.argv[1:] == ["upload"]:
        publisher.upload()
    else:
        raise SystemExit("Expected prepare, sign KEY or upload")
