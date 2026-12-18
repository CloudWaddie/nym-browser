import fcntl
import hashlib
import json
import shutil
import socket
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from updates import update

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

    def package(self, version, output, previous=None):
        (self.source / "Browser/nym-bin").write_text(f"release {version}")
        subprocess.run(
            [
                sys.executable,
                SCRIPTS / "release.py",
                "--bundle",
                self.source,
                "--version",
                str(version),
                "--key",
                self.key,
                "--output",
                output,
                *(["--previous", previous] if previous else []),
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
        self.package(2, self.assets)
        output = self.work / "candidate"
        for version in (1, 2):
            with self.assertRaises(subprocess.CalledProcessError):
                self.package(version, output, self.assets)
            self.assertFalse(output.exists())
        self.package(3, output, self.assets)
        self.assertEqual(
            json.loads((output / update.MANIFEST).read_bytes())["version"], 3
        )
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.key],
            check=True,
        )
        with self.assertRaises(subprocess.CalledProcessError):
            self.package(4, self.work / "wrong-key", output)
        self.assertFalse((self.work / "wrong-key").exists())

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
