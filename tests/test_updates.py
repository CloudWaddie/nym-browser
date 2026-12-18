import fcntl
import hashlib
import json
import shutil
import socket
import subprocess
import sys
import tarfile
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from updates import release, release_set, update

SCRIPTS = Path(__file__).resolve().parents[1] / "updates"


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(
            self.enterContext(TemporaryDirectory(prefix="nym-", dir="/tmp"))
        )
        self.proxy = self.enterContext(socket.socket(socket.AF_UNIX))
        path = self.work / "socks"
        self.proxy.bind(str(path))
        self.uri = path.as_uri()
        self.key = self.work / "offline.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.key],
            check=True,
        )
        self.source = self.work / "source"
        (self.source / "Browser").mkdir(parents=True)
        shutil.copyfile(SCRIPTS / "update.py", self.source / "update.py")
        for name in ("nym-browser", "update.py", "Browser/nym-bin"):
            (self.source / name).touch(mode=0o755)
            (self.source / name).chmod(0o755)
        self.root = self.work / "nym-browser"
        self.assets = self.work / "latest"

    def package(self, version, output, previous=None, platform=None, bundle=None):
        if bundle is None:
            bundle = self.source
            (bundle / "Browser/nym-bin").write_text(f"release {version}")
        subprocess.run(
            [
                sys.executable,
                SCRIPTS / "release.py",
                "--bundle",
                bundle,
                "--version",
                str(version),
                "--key",
                self.key,
                "--output",
                output,
                *(["--previous", previous] if previous else []),
                *(["--platform", platform] if platform else []),
            ],
            capture_output=True,
            check=True,
        )

    def releases(self):
        first = self.work / "first"
        self.package(1, first)
        with tarfile.open(first / update.ARCHIVE) as archive:
            archive.extractall(self.work, filter="data")
        self.package(2, self.assets)

    def run_update(self, action):
        self.requests = []

        def download(proxy, target, limit):
            self.requests.append(target.name)
            shutil.copyfile(self.assets / target.name, target)

        with patch.object(update, "fetch", download):
            return update.update(self.root, action, self.uri)

    def apply(self, code):
        result = subprocess.run(
            [self.root / "update.py", "apply"], capture_output=True, check=False
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stdout)

    def test_signed_upgrade_then_replay(self):
        self.releases()
        profile = self.work / "profile"
        profile.write_text("unchanged")
        self.assertFalse((self.source / update.RELEASE).exists())
        self.assertEqual(
            self.run_update("check"), {"status": "available", "version": 2}
        )
        self.assertEqual(self.requests, [update.MANIFEST, update.SIGNATURE])
        self.assertEqual(self.run_update("stage"), {"status": "staged", "version": 2})
        self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 1")
        self.assertEqual(self.apply(10), {"status": "applied", "version": 2})
        self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 2")
        self.assertEqual(profile.read_text(), "unchanged")
        self.assertEqual(self.run_update("stage"), {"status": "current", "version": 2})
        self.assertNotIn(update.ARCHIVE, self.requests)
        self.assets = self.work / "first"
        with self.assertRaises(ValueError):
            self.run_update("stage")
        self.assertNotIn(update.ARCHIVE, self.requests)
        self.assertEqual(self.apply(0), {"status": "current", "version": 2})

    def test_release_must_advance_the_same_signing_key(self):
        self.package(2, self.assets, platform="linux-x86_64")
        output = self.work / "candidate"
        for version in (1, 2):
            with self.assertRaises(subprocess.CalledProcessError):
                self.package(version, output, self.assets)
            self.assertFalse(output.exists())
        self.package(3, output, self.assets, platform="linux-x86_64")
        self.assertEqual(
            json.loads((output / "manifest.json").read_bytes())["version"], 3
        )
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.key],
            check=True,
        )
        with self.assertRaises(subprocess.CalledProcessError):
            self.package(4, self.work / "wrong-key", output)
        self.assertFalse((self.work / "wrong-key").exists())

    def test_arm64_updates_only_with_matching_host_install_and_signature(self):
        platform = "linux-aarch64"
        archive = "nym-browser-linux-aarch64.tar.gz"
        manifest = "manifest-linux-aarch64.json"
        first = self.work / "first"
        intel = self.work / "intel"
        self.package(1, first, platform=platform)
        self.package(2, intel, platform="linux-x86_64")
        self.package(3, self.assets, intel, platform)
        with tarfile.open(first / archive) as tar:
            tar.extractall(self.work, filter="data")
        for system, machine in (
            ("Linux", "x86_64"),
            ("Linux", "armv7l"),
            ("Darwin", "aarch64"),
        ):
            host = SimpleNamespace(sysname=system, machine=machine)
            with self.subTest(host=host), patch("os.uname", return_value=host):
                self.assertEqual(self.run_update("stage"), {"status": "unsupported"})
                self.assertEqual(self.requests, [])
        host = SimpleNamespace(sysname="Linux", machine="aarch64")
        with patch("os.uname", return_value=host):
            original = self.assets
            self.assets = intel
            for suffix in ("", ".sig"):
                shutil.copyfile(
                    intel / ("manifest.json" + suffix), intel / (manifest + suffix)
                )
            with self.assertRaises(ValueError):
                self.run_update("stage")
            self.assertEqual(self.requests, [manifest, manifest + ".sig"])
            self.assets = original
            self.assertEqual(
                self.run_update("stage"), {"status": "staged", "version": 3}
            )
            self.assertEqual(self.requests, [manifest, manifest + ".sig", archive])
            (self.root / update.PENDING / archive).write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                self.run_update("apply")
            self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 1")
            self.run_update("stage")
            self.assertEqual(
                self.run_update("apply"), {"status": "applied", "version": 3}
            )
            self.assertEqual(self.requests, [])
            self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 3")
            with tarfile.open(intel / "nym-browser-linux-x86_64.tar.gz") as tar:
                marker = json.load(tar.extractfile("nym-browser/release.json"))
            self.assertEqual(set(marker), {"key", "version"})
            (self.root / update.RELEASE).write_text(json.dumps(marker))
            self.assertEqual(self.run_update("check"), {"status": "unsupported"})
            self.assertEqual(self.requests, [])

    def test_release_set_keeps_each_archive_with_its_own_manifest(self):
        builds = self.work / "builds"
        builds.mkdir()
        expected = set()
        for platform in release.PLATFORMS:
            bundle = self.work / platform
            if platform.startswith("linux-"):
                shutil.copytree(self.source, bundle)
            else:
                base = "Nym Browser.app/Contents/MacOS"
                names = (
                    ("nym-browser.exe", "Browser/nym-bin.exe")
                    if platform == release.WINDOWS
                    else (f"{base}/nym-browser", f"{base}/nym-bin")
                )
                for name in names:
                    (bundle / name).parent.mkdir(exist_ok=True, parents=True)
                    (bundle / name).touch(mode=0o755)
            with tarfile.open(builds / f"unsigned-{platform}.tar.gz", "w:gz") as tar:
                tar.add(bundle, arcname="nym-browser")
            expected.update(update.asset_names(platform))
        release_set.sign_all(builds, 4, self.key, self.assets)
        self.assertEqual({item.name for item in self.assets.iterdir()}, expected)
        self.assertEqual(len(expected), 15)
        for platform in release.PLATFORMS:
            filename, manifest, _ = update.asset_names(platform)
            meta = json.loads((self.assets / manifest).read_bytes())
            self.assertEqual(meta["platform"], platform)
            self.assertEqual(meta["version"], 4)
            with (self.assets / filename).open("rb") as stream:
                update.verify_archive(stream, meta)

    def test_manual_archives_are_signed_without_an_updater(self):
        self.package(1, self.assets, platform="linux-x86_64")
        with tarfile.open(self.assets / "nym-browser-linux-x86_64.tar.gz") as tar:
            marker = json.load(tar.extractfile("nym-browser/release.json"))
        for platform in ("windows-x86_64", "macos-x86_64", "macos-aarch64"):
            with self.subTest(platform=platform):
                base = self.work / platform
                bundle = base / "nym-browser"
                windows = platform == "windows-x86_64"
                if windows:
                    (bundle / "Browser").mkdir(parents=True)
                    (bundle / "nym-browser.exe").write_bytes(b"launcher")
                    (bundle / "Browser/nym-bin.exe").write_bytes(b"browser")
                else:
                    app = bundle / "Nym Browser.app/Contents"
                    (app / "MacOS").mkdir(parents=True)
                    (app / "MacOS/nym-browser").touch(mode=0o755)
                    (app / "MacOS/nym-bin").touch(mode=0o755)
                    (app / "_CodeSignature").mkdir()
                    (app / "_CodeSignature/CodeResources").write_bytes(b"signature")
                    (app / "MacOS/link").symlink_to("../_CodeSignature/CodeResources")
                with tarfile.open(base / "unsigned.tar.gz", "w:gz") as tar:
                    tar.add(bundle, arcname="nym-browser")
                release.extract_bundle(
                    base / "unsigned.tar.gz", base / "stage", platform
                )
                staged = base / "stage/nym-browser"
                assets = base / "assets"
                with self.assertRaises(subprocess.CalledProcessError):
                    self.package(1, assets, self.assets, platform, staged)
                self.package(2, assets, self.assets, platform, staged)
                extension = "zip" if windows else "tar.gz"
                archive = f"nym-browser-{platform}.{extension}"
                manifest = f"manifest-{platform}.json"
                self.assertEqual(
                    {path.name for path in assets.iterdir()},
                    {archive, manifest, manifest + ".sig"},
                )
                data = update.verified_manifest(assets, marker, platform)
                self.assertEqual(data["version"], 2)
                with (assets / archive).open("rb") as stream:
                    update.verify_archive(stream, data)
                installed = base / "install/nym-browser"
                if windows:
                    with zipfile.ZipFile(assets / archive) as zip_file:
                        zip_file.extractall(installed.parent)
                    self.assertEqual(
                        (installed / "nym-browser.exe").read_bytes(), b"launcher"
                    )
                    self.assertEqual(
                        (installed / "Browser/nym-bin.exe").read_bytes(), b"browser"
                    )
                else:
                    with tarfile.open(assets / archive) as tar:
                        tar.extractall(installed.parent, filter="data")
                    link = installed / "Nym Browser.app/Contents/MacOS/link"
                    self.assertEqual(
                        link.readlink(), Path("../_CodeSignature/CodeResources")
                    )
                    self.assertEqual(link.read_bytes(), b"signature")
                for name in ("update.py", "release.json"):
                    self.assertFalse((installed / name).exists())
                self.assertEqual(
                    update.update(installed, "check"), {"status": "unsupported"}
                )
                (staged / "release.json").write_text("{}")
                with self.assertRaises(ValueError):
                    release.validate_source(staged, platform)
                (staged / "release.json").unlink()
                if windows:
                    (staged / "NYM-BROWSER.EXE").touch()
                else:
                    (staged / "link").symlink_to("../../../offline.pem")
                with self.assertRaises(ValueError):
                    release.validate_source(staged, platform)

    def test_unsafe_unsigned_members_are_never_signed(self):
        for index, (platform, name, kind, target) in enumerate(
            (
                ("windows-x86_64", "link", tarfile.SYMTYPE, "file"),
                ("macos-x86_64", "link", tarfile.LNKTYPE, "nym-browser/file"),
                ("macos-aarch64", "../escape", tarfile.REGTYPE, ""),
                ("macos-aarch64", "link", tarfile.SYMTYPE, "../offline.pem"),
                ("macos-x86_64", "link", tarfile.SYMTYPE, str(self.key)),
            )
        ):
            with self.subTest(platform=platform, name=name, target=target):
                unsigned = self.work / "unsigned.tar.gz"
                with tarfile.open(unsigned, "w:gz") as tar:
                    tar.addfile(tarfile.TarInfo("nym-browser/file"))
                    member = tarfile.TarInfo("nym-browser/" + name)
                    member.type = kind
                    member.linkname = target
                    tar.addfile(member)
                with self.assertRaises(ValueError):
                    release.extract_bundle(unsigned, self.work / str(index), platform)
        (self.source / "extra").hardlink_to(self.source / "nym-browser")
        with self.assertRaises(subprocess.CalledProcessError):
            self.package(1, self.assets)
        self.assertFalse(self.assets.exists())

    def test_unsigned_dev_build_has_no_network_or_state(self):
        for action in ("check", "stage", "apply"):
            with patch.object(update, "fetch") as fetch:
                self.assertEqual(
                    update.update(self.source, action), {"status": "unsupported"}
                )
                fetch.assert_not_called()
        self.assertFalse((self.source / update.PENDING).exists())

    def test_no_signing_key_in_bundle_or_symlinks(self):
        self.key = self.key.rename(self.source / "private.pem")
        with self.assertRaises(subprocess.CalledProcessError):
            self.package(1, self.assets)
        self.key = self.key.rename(self.work / "private.pem")
        (self.source / "linked").symlink_to(self.key)
        with self.assertRaises(subprocess.CalledProcessError):
            self.package(1, self.assets)

    def test_bad_metadata_rejected_before_download(self):
        self.releases()
        for name in (update.MANIFEST, update.SIGNATURE):
            with self.subTest(name=name):
                file = self.assets / name
                original = file.read_bytes()
                file.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                with self.assertRaises(subprocess.CalledProcessError):
                    self.run_update("stage")
                self.assertNotIn(update.ARCHIVE, self.requests)
                self.assertFalse((self.root / update.DOWNLOAD).exists())
                file.write_bytes(original)

    def test_different_signer_cannot_replace_installed_key(self):
        self.releases()
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.key],
            check=True,
        )
        self.assets = self.work / "other"
        self.package(3, self.assets)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_update("stage")
        self.assertNotIn(update.ARCHIVE, self.requests)

    def test_corrupt_archive_rejected_before_staging(self):
        self.releases()
        archive = self.assets / update.ARCHIVE
        data = archive.read_bytes()
        for bad in (data[:-1], data[:-1] + bytes([data[-1] ^ 1])):
            archive.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.run_update("stage")
            self.assertFalse((self.root / update.PENDING).exists())

    def test_reverify_on_apply(self):
        self.releases()
        for name in (update.ARCHIVE, update.MANIFEST, update.SIGNATURE):
            self.run_update("stage")
            (self.root / update.PENDING / name).write_bytes(b"modified")
            self.assertEqual(self.apply(1), {"status": "error"})
            self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 1")
            self.assertFalse((self.root / update.PENDING).exists())

    def test_busy_or_failed_exchange_preserves_original(self):
        self.releases()
        self.run_update("stage")
        with (self.root / update.RELEASE).open() as marker:
            fcntl.flock(marker, fcntl.LOCK_EX)
            self.assertEqual(self.apply(1), {"status": "error"})
            self.assertTrue((self.root / update.PENDING).is_dir())
        with (
            patch.object(update, "exchange", side_effect=OSError("unsupported")),
            self.assertRaises(OSError),
        ):
            update.update(self.root, "apply")
        self.assertFalse((self.root / update.PENDING).exists())
        self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 1")

    def test_even_signed_links_and_traversal_are_rejected(self):
        self.releases()
        target = self.assets / update.ARCHIVE
        manifest = self.assets / update.MANIFEST
        original = self.work / "original"
        with tarfile.open(target) as archive:
            archive.extractall(original, filter="data")
        for name, kind in (
            ("nym-browser/linked", tarfile.SYMTYPE),
            ("nym-browser/../../profile", tarfile.REGTYPE),
        ):
            with tarfile.open(target, "w:gz") as archive:
                archive.add(original / "nym-browser", arcname="nym-browser")
                member = tarfile.TarInfo(name)
                member.type = kind
                member.linkname = "Browser/nym-bin"
                archive.addfile(member)
            data = json.loads(manifest.read_bytes())
            data.update(
                size=target.stat().st_size,
                sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            )
            manifest.write_text(json.dumps(data))
            subprocess.run(
                [
                    "openssl",
                    "pkeyutl",
                    "-sign",
                    "-rawin",
                    "-inkey",
                    self.key,
                    "-in",
                    manifest,
                    "-out",
                    self.assets / update.SIGNATURE,
                ],
                check=True,
            )
            self.run_update("stage")
            self.assertEqual(self.apply(1), {"status": "error"})
            self.assertFalse((self.work / "profile").exists())
            self.assertEqual((self.root / "Browser/nym-bin").read_text(), "release 1")

    def test_private_socks_only_and_remote_dns(self):
        self.releases()
        for uri in ("http://localhost", "file:///tmp/nym-../socks", self.uri + "?x"):
            with self.assertRaises(ValueError):
                update.proxy_url(uri)
        self.proxy.listen()
        self.proxy.settimeout(5)
        with subprocess.Popen(
            [self.root / "update.py", "check", self.uri],
            stdout=subprocess.PIPE,
            env={"no_proxy": "*", "NO_PROXY": "*"},
        ) as process:
            client, _ = self.proxy.accept()
            with client:
                client.settimeout(5)
                version, count = client.recv(2, socket.MSG_WAITALL)
                self.assertEqual(version, 5)
                self.assertIn(0, client.recv(count, socket.MSG_WAITALL))
                client.sendall(b"\x05\x00")
                request = b"\x05\x01\x00\x03\x0agithub.com\x01\xbb"
                self.assertEqual(client.recv(len(request), socket.MSG_WAITALL), request)
            stdout, _ = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 1)
            self.assertEqual(json.loads(stdout), {"status": "error"})
