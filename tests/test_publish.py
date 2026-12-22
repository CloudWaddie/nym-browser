import hashlib
import io
import json
import os
import subprocess
import tarfile
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from updates import publish, release, update


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.sha = "a" * 40
        self.enterContext(
            patch.dict(
                os.environ,
                VERSION="5",
                GITHUB_REPOSITORY="CloudWaddie/nym-browser",
                GITHUB_RUN_ID="123",
                GITHUB_REF_NAME="main",
                GITHUB_SHA=self.sha,
                PLATFORM=release.WINDOWS,
            )
        )
        self.key = self.root / "key"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.key],
            check=True,
        )
        self.public = subprocess.check_output(
            ["openssl", "pkey", "-in", self.key, "-pubout", "-outform", "DER"]
        )
        self.head = self.sha
        self.tags = []
        self.stable = {"tag_name": "v4", "draft": False, "prerelease": False}
        self.releases = [self.stable]
        self.assets = {}
        self.data = {}
        self.uploads = []
        self.fail_at = None
        self.enterContext(patch.object(publish, "gh", self.github))
        for platform in release.PLATFORMS:
            bundle = self.root / platform
            if platform in release.MACOS:
                base = "Nym Browser.app/Contents/MacOS"
                names = [f"{base}/nym-browser", f"{base}/nym-bin"]
            elif platform == release.WINDOWS:
                names = ["nym-browser.exe", "Browser/nym-bin.exe"]
            else:
                names = ["nym-browser", "update.py", "Browser/nym-bin"]
            for name in names:
                path = bundle / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch(mode=0o755)
            if platform in release.MACOS:
                (path.parent / "link").symlink_to("nym-bin")
            self.archive(platform)
        previous = self.root / "previous"
        release.package(
            self.root / update.LEGACY_PLATFORM,
            self.key,
            4,
            previous,
            platform=update.LEGACY_PLATFORM,
        )
        self.stable["assets"] = [
            self.asset(name, (previous / name).read_bytes())
            for name in update.asset_names(update.LEGACY_PLATFORM)[1:]
        ]

    def archive(self, platform):
        with tarfile.open(self.root / f"unsigned-{platform}.tar.gz", "w:gz") as tar:
            tar.add(self.root / platform, arcname="nym-browser")

    def asset(self, name, data):
        identifier = len(self.data) + 1
        self.data[identifier] = data
        return {
            "id": identifier,
            "name": name,
            "size": len(data),
            "state": "uploaded",
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }

    def github(self, command, action, *args):
        if command == "release":
            tag, *flags = args
            self.assertEqual(tag, "v5")
            if action == "create":
                self.assertEqual(len(self.releases), 1)
                self.assertIn("--prerelease", flags)
                self.assertIn("--latest=false", flags)
                self.assertIn("in progress", flags[flags.index("--title") + 1])
                target = flags[flags.index("--target") + 1]
                self.assertEqual(target, self.sha)
                self.tags.append(
                    {"ref": "refs/tags/v5", "object": {"type": "commit", "sha": target}}
                )
                self.releases.append(
                    {
                        "id": 7,
                        "tag_name": tag,
                        "target_commitish": target,
                        "body": flags[flags.index("--notes") + 1],
                        "draft": False,
                        "prerelease": True,
                    }
                )
                return
            self.assertEqual(action, "upload")
            (path,) = flags
            if path.name == self.fail_at:
                raise OSError("Interrupted transfer")
            self.assertNotIn(path.name, self.assets)
            self.uploads.append(path.name)
            self.assets[path.name] = self.asset(path.name, path.read_bytes())
            return
        self.assertEqual(command, "api")
        route = action.removeprefix("repos/{owner}/{repo}/")
        if route == "git/ref/heads/main":
            return json.dumps({"object": {"sha": self.head}})
        if route == "releases/latest":
            return json.dumps(self.stable)
        if route.startswith("releases/assets/"):
            return self.data[int(route.split("/")[-1])]
        if route == "releases/7":
            self.assertIn("PATCH", args)
            self.assertIn("prerelease=false", args)
            self.assertIn("make_latest=true", args)
            self.assertEqual(len(self.assets), 15)
            self.stable = self.releases[-1]
            self.stable["prerelease"] = False
            return json.dumps(self.stable)
        self.assertEqual(args, ("--paginate", "--slurp"))
        items = {
            "git/matching-refs/tags/v": self.tags,
            "releases": self.releases,
            "releases/7/assets": list(self.assets.values()),
        }[route]
        return json.dumps([items[:1], items[1:]])

    def publish(self, platform):
        with (
            TemporaryDirectory() as work,
            chdir(work),
            patch.dict(os.environ, PLATFORM=platform),
        ):
            Path("builds").mkdir()
            filename = f"unsigned-{platform}.tar.gz"
            (Path("builds") / filename).write_bytes((self.root / filename).read_bytes())
            Path("public.der").write_bytes(self.public)
            job = publish.Publisher()
            job.prepare()
            job.sign(self.key)
            job.upload()

    def test_queued_macs_do_not_block_signed_windows_or_linux(self):
        for platform in (release.WINDOWS, *update.LINUX_PLATFORMS):
            self.publish(platform)
        self.assertEqual(len(self.assets), 9)
        self.assertEqual(self.stable["tag_name"], "v4")
        self.assertTrue(self.releases[-1]["prerelease"])
        self.publish(release.MACOS[1])
        self.assertEqual(self.stable["tag_name"], "v4")
        self.publish(release.MACOS[0])
        self.assertEqual(self.stable["tag_name"], "v5")
        self.assertEqual(set(self.uploads), publish.EXPECTED)
        with self.assertRaises(ValueError):
            self.publish(release.WINDOWS)

    def test_partial_retry_only_adds_missing_files_for_the_same_build(self):
        platform = release.MACOS[0]
        archive, manifest, signature = update.asset_names(platform)
        self.fail_at = signature
        with self.assertRaises(OSError):
            self.publish(platform)
        self.assertEqual(self.uploads, [archive, manifest])
        self.fail_at = None
        self.publish(release.WINDOWS)
        self.publish(platform)
        self.publish(platform)
        self.assertEqual(len(self.uploads), 6)
        (self.root / platform / "extra").touch()
        self.archive(platform)
        with self.assertRaisesRegex(ValueError, "different bytes"):
            self.publish(platform)
        self.assertEqual(len(self.uploads), 6)

    def test_manually_installed_linux_prerelease_only_tolerates_previous_on_check(self):
        platform = update.LEGACY_PLATFORM
        self.publish(platform)
        self.publish(platform)
        archive, manifest, signature = update.asset_names(platform)
        data = self.data[self.assets[archive]["id"]]
        with tarfile.open(fileobj=io.BytesIO(data)) as bundle:
            bundle.extractall(self.root, filter="data")
        root = self.root / "nym-browser"
        current = self.root / "previous"
        older = self.root / "older"
        release.package(self.root / platform, self.key, 3, older, platform=platform)

        def download(proxy, path, limit):
            self.assertIn(path.name, (manifest, signature))
            path.write_bytes((current / path.name).read_bytes())

        with (
            patch.object(update, "linux_platform", return_value=platform),
            patch.object(update, "proxy_url", return_value="fixture"),
            patch.object(update, "fetch", download),
        ):
            expected = {"status": "current", "version": 5}
            self.assertEqual(update.update(root, "check"), expected)
            with self.assertRaises(ValueError):
                update.update(root, "stage")
            current = older
            with self.assertRaises(ValueError):
                update.update(root, "check")
            current = self.root / "promoted"
            current.mkdir()
            for name in (manifest, signature):
                (current / name).write_bytes(self.data[self.assets[name]["id"]])
            self.assertEqual(update.update(root, "check"), expected)
            self.assertFalse((root / update.PREVIOUS).exists())
            current = self.root / "previous"
            with self.assertRaises(ValueError):
                update.update(root, "check")

    def test_partial_release_rejects_wrong_run_tag_branch_and_newer_versions(self):
        self.publish(release.WINDOWS)
        job = publish.Publisher()
        other = "b" * 40
        for fields, change in (
            (self.releases[-1], {"body": "other run"}),
            (self.releases[-1], {"draft": True}),
            (self.releases[-1], {"target_commitish": other}),
            (self.releases[-1], {"immutable": True}),
            (self.tags[0]["object"], {"sha": other}),
        ):
            with patch.dict(fields, change), self.assertRaises(ValueError):
                job.inspect()
        with patch.object(self, "head", other), self.assertRaises(ValueError):
            job.inspect()
        self.tags.append({"ref": "refs/tags/v6", "object": {}})
        with self.assertRaises(ValueError):
            job.inspect()

    def test_corruption_or_extra_asset_prevents_promotion(self):
        for platform in release.PLATFORMS[:-1]:
            self.publish(platform)
        last = release.PLATFORMS[-1]
        archive, _, signature = update.asset_names(release.WINDOWS)
        for name in (archive, signature, "unexpected"):
            corrupt = self.asset(name, bytes(64))
            with (
                patch.dict(self.assets, {name: corrupt}),
                self.assertRaises((ValueError, subprocess.CalledProcessError)),
            ):
                self.publish(last)
            self.assertEqual(self.stable["tag_name"], "v4")
