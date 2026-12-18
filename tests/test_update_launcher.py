import os
import shutil
import socket
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from updates import update

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.getuid() == 0, "the browser launcher refuses to run as root")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(
            self.enterContext(TemporaryDirectory(prefix="nym-", dir="/tmp"))
        )
        key = self.work / "offline.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", key], check=True
        )
        self.source = self.work / "source"
        (self.source / "Browser").mkdir(parents=True)
        shutil.copy(ROOT / "nym-browser", self.source)
        shutil.copy(ROOT / "updates/update.py", self.source)
        self.root = self.work / "nym-browser"
        self.pending = self.root / update.PENDING
        for version in (1, 2):
            binary = self.source / "Browser/nym-bin"
            binary.write_text(
                "#!/bin/sh\n"
                "if [ -f ../release.json ] && flock -n .. true; then exit 3; fi\n"
                f'echo "release {version}: $6"\n'
            )
            binary.chmod(0o755)
            assets = self.work / f"release-{version}"
            subprocess.run(
                [
                    sys.executable,
                    ROOT / "updates/release.py",
                    "--bundle",
                    self.source,
                    "--key",
                    key,
                    "--version",
                    str(version),
                    "--output",
                    assets,
                ],
                check=True,
            )
        with tarfile.open(self.work / "release-1" / update.ARCHIVE) as archive:
            archive.extractall(self.work, filter="data")

    def launch(self, root):
        return subprocess.check_output(
            [root / "nym-browser", "launch argument"],
            text=True,
            env={"HOME": str(self.work), "PATH": "/usr/bin:/bin"},
            timeout=10,
        ).strip()

    def test_launcher_applies_and_relocks_new_bundle_before_starting_browser(self):
        shutil.copytree(self.work / "release-2", self.pending)
        self.assertEqual(self.launch(self.root), "release 2: launch argument")
        self.assertFalse(self.pending.exists())

    def test_launcher_rejects_tampered_bundle_and_starts_existing_browser(self):
        shutil.copytree(self.work / "release-2", self.pending)
        (self.pending / update.ARCHIVE).write_bytes(b"corrupt")
        self.assertEqual(self.launch(self.root), "release 1: launch argument")
        self.assertFalse(self.pending.exists())

    def test_unsigned_launcher_ignores_staged_files(self):
        pending = self.source / update.PENDING
        shutil.copytree(self.work / "release-1", pending)
        self.assertEqual(self.launch(self.source), "release 2: launch argument")
        self.assertTrue(pending.exists())

    def test_cancel_stage_stops_curl_and_cleans_partial_download(self):
        proxy = self.enterContext(socket.socket(socket.AF_UNIX))
        path = self.work / "socks"
        proxy.bind(str(path))
        proxy.listen()
        proxy.settimeout(5)
        with subprocess.Popen(
            [self.root / "update.py", "stage", path.as_uri()]
        ) as proc:
            client, _ = proxy.accept()
            with client:
                client.settimeout(5)
                version, count = client.recv(2, socket.MSG_WAITALL)
                self.assertEqual(version, 5)
                self.assertIn(0, client.recv(count, socket.MSG_WAITALL))
                proc.terminate()
                self.assertNotEqual(proc.wait(timeout=5), 0)
                self.assertEqual(client.recv(1), b"")
        self.assertFalse((self.root / update.DOWNLOAD).exists())
        self.assertFalse(self.pending.exists())
