import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZipFile

APP = Path(__file__).resolve().parents[1] / "dist/nym-browser/Browser"


class BundleTests(unittest.TestCase):
    def test_proxy_defaults(self):
        with ZipFile(APP / "browser/omni.ja") as browser:
            prefs = browser.read("defaults/preferences/000-mullvad-browser.js").decode()
            for key, value in {
                "network.proxy.type": 1,
                "network.proxy.socks": "file:///dev/null",
                "network.proxy.socks5_remote_dns": True,
                "network.proxy.no_proxies_on": "",
                "network.proxy.allow_hijacking_localhost": True,
                "network.proxy.failover_direct": False,
                "network.proxy.allow_bypass": False,
                "network.trr.mode": 5,
                "network.dns.disabled": True,
                "media.peerconnection.enabled": False,
            }.items():
                self.assertIn(f'pref("{key}", {json.dumps(value)}, locked);', prefs)
            self.assertNotIn("doh-mullvad", prefs)
            base = browser.read("defaults/preferences/001-base-profile.js")
            self.assertIn(b'pref("privacy.resistFingerprinting", true, locked);', base)

    def test_distribution(self):
        self.assertFalse((APP / "updater").exists())
        self.assertEqual(
            {p.name for p in (APP / "distribution/extensions").glob("*.xpi")},
            {
                "uBlock0@raymondhill.net.xpi",
                "{73a6fe31-595d-460b-a920-fcc0f8843232}.xpi",
            },
        )
        for path in (APP / "omni.ja", APP / "browser/omni.ja"):
            with ZipFile(path) as archive:
                self.assertNotRegex(
                    "\n".join(archive.namelist()).lower(),
                    r"/(torconnect|torcircuit|onionservices|abouttor)/",
                )

    @unittest.skipUnless(
        os.getenv("NYM_TEST_LIVE") == "1", "contacts a real Nym gateway"
    )
    def test_live_mixnet(self):
        script = APP / "network/route.py"
        with subprocess.Popen(
            [sys.executable, script, "mixnet"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as proc:
            try:
                status = json.loads(proc.stdout.readline())
                self.assertIn("ready", status)
                path = Path(urlparse(status["ready"]).path)
                self.assertTrue(path.is_socket())
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                page = subprocess.check_output(
                    [
                        "curl",
                        "--fail",
                        "--silent",
                        "--show-error",
                        "--noproxy",
                        "",
                        "--max-time",
                        "40",
                        "--proxy",
                        f"socks5h://localhost{path}",
                        "https://example.com/",
                    ]
                )
                self.assertIn(b"Example Domain", page)
            finally:
                proc.stdin.close()
                proc.wait(timeout=15)
            self.assertFalse(path.parent.exists())
