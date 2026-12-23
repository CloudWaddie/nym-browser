import io
import json
import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from updates import native, release, update


class NativeUpdates(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.key = self.work / "key"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.key],
            check=True,
        )

    def package(self, target, version):
        source = self.work / target / "unsigned"
        names = (
            [
                "Browser/nym-bin.exe",
                "nym-browser.exe",
                "Browser/browser/application.ini",
                "Browser/network/nym-route/nym-route.exe",
            ]
            if target == release.WINDOWS
            else [
                native.APP + "/Contents/" + name
                for name in (
                    "MacOS/nym-browser",
                    "MacOS/nym-bin",
                    "Resources/network/nym-route/nym-route",
                )
            ]
        )
        for name in names:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(version))
            path.chmod(0o755)
        assets = source.parent / str(version)
        release.package(source, self.key, version, assets, platform=target)
        return assets

    def install(self, target):
        self.target = target
        old = self.package(target, 6)
        self.assets = self.package(target, 7)
        self.archive, self.manifest, self.signature = update.asset_names(target)
        dest = old.parent / "installed"
        if target == release.WINDOWS:
            with (old / self.archive).open("rb") as stream:
                self.root = native.extract_windows(stream, dest)
        else:
            release.extract_bundle(old / self.archive, dest, target)
            self.root = dest / "nym-browser"
        self.marker = self.root / update.NATIVE_RELEASE
        self.current = json.loads(self.marker.read_bytes())
        self.assertEqual(
            (self.current["platform"], self.current["version"]), (target, 6)
        )
        self.pending = self.root / update.PENDING

    def perform(self, action):
        self.requests = []

        def fetch(route, path, limit):
            self.requests.append(path.name)
            shutil.copyfile(self.assets / path.name, path)

        return native.run(self.root, self.target, [action, "private", "15"], fetch)

    def test_signed_native_metadata_and_replay(self):
        for target in (release.WINDOWS, *release.MACOS):
            with self.subTest(platform=target):
                self.install(target)
                self.assertEqual(
                    self.perform("check"), {"status": "available", "version": 7}
                )
                self.assertEqual(self.requests, [self.manifest, self.signature])
                self.assets = self.assets.parent / "6"
                self.assertEqual(
                    self.perform("stage"), {"status": "current", "version": 6}
                )
                self.assertNotIn(self.archive, self.requests)
                previous = self.root / update.PREVIOUS
                previous.write_text("5")
                self.assets = self.package(target, 5)
                self.assertEqual(
                    self.perform("check"), {"status": "current", "version": 6}
                )
                with self.assertRaises(ValueError):
                    self.perform("stage")
                self.assertNotIn(self.archive, self.requests)
                self.assets = self.assets.parent / "6"
                self.perform("check")
                self.assertFalse(previous.exists())
                self.assets = self.assets.parent / "5"
                with self.assertRaises(ValueError):
                    self.perform("check")

    def test_windows_prepare_never_swaps_a_live_browser(self):
        self.install(release.WINDOWS)
        (self.root / update.DOWNLOAD).mkdir()
        self.assertEqual(self.perform("stage")["status"], "staged")
        archive = self.pending / self.archive
        contents = archive.read_bytes()
        archive.write_bytes(contents[:-1] + bytes([contents[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, "Archive mismatch"):
            self.perform("apply")
        self.assertFalse(self.pending.exists())
        self.perform("stage")
        self.assertEqual(self.perform("apply")["version"], 7)
        self.assertEqual(self.requests, [])
        self.assertEqual((self.root / "nym-bin.exe").read_text(), "6")
        self.assertEqual(
            (self.root.parent / native.NEXT / "nym-bin.exe").read_text(), "7"
        )

    def test_wrong_platform_and_marker_are_not_installable(self):
        self.install(release.WINDOWS)
        other = self.package(release.MACOS[0], 8)
        for old, new in zip(
            update.asset_names(release.MACOS[0])[1:], (self.manifest, self.signature)
        ):
            shutil.copyfile(other / old, self.assets / new)
        with self.assertRaises(ValueError):
            self.perform("stage")
        self.assertNotIn(self.archive, self.requests)
        with self.assertRaises(ValueError):
            native.check_marker(self.root, {**self.current, "key": "f" * 64}, 6)
        with self.assertRaises(ValueError):
            native.check_marker(self.root, self.current, 7)

    def test_mac_integrity_failure_and_unrelated_files_keep_the_old_bundle(self):
        original = subprocess.run

        def command(args, **kwargs):
            if args[0] == "/usr/bin/codesign":
                raise subprocess.CalledProcessError(1, args)
            return original(args, **kwargs)

        for target in release.MACOS:
            self.install(target)
            extra = self.root / "profile"
            extra.mkdir()
            self.assertEqual(self.perform("check"), {"status": "unsupported"})
            self.assertEqual(self.requests, [])
            extra.rmdir()
            self.perform("stage")
            with (
                patch("updates.native.subprocess.run", side_effect=command),
                self.assertRaises(subprocess.CalledProcessError),
            ):
                self.perform("apply")
            self.assertEqual(json.loads(self.marker.read_bytes()), self.current)
            self.assertFalse(self.pending.exists())

    def test_unsafe_windows_entries_rejected(self):
        for name in (
            "../escape",
            "nym-browser/../escape",
            "nym-browser/C:/file",
            "nym-browser/file:stream",
            "nym-browser/CON",
            "nym-browser/file.",
            "nym-browser/a\\b",
        ):
            with self.subTest(name=name):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, "w") as archive:
                    archive.writestr(name, "bad")
                with self.assertRaises(ValueError):
                    native.extract_windows(stream, self.work)
