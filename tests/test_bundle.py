import getpass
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
    def test_route_button_precedes_the_address_field_on_every_tab(self):
        with ZipFile(APP / "browser/omni.ja") as browser:
            chrome = browser.read("chrome/browser/content/browser/browser.xhtml")
            self.assertEqual(chrome.count(b'id="nym-route"'), 1)
            self.assertRegex(
                chrome,
                rb'<toolbarbutton id="nym-route"[^>]+/>\s*<toolbaritem id="urlbar-container"',
            )
            self.assertNotIn(b'id="nym-info"', chrome)
        with ZipFile(APP / "omni.ja") as toolkit:
            layout = toolkit.read(
                "moz-src/browser/components/customizableui/CustomizableUI.sys.mjs"
            )
            self.assertRegex(layout, rb'"nym-route",\s*"urlbar-container"')

    def test_branding_across_locales_and_default_pages(self):
        root = "chrome/browser/content/browser/"
        with ZipFile(APP / "browser/omni.ja") as browser:
            for path in browser.namelist():
                if path.endswith(
                    (
                        "/brand.ftl",
                        "/brand.properties",
                        "/mullvad-about-wordmark-en.ftl",
                    )
                ):
                    values = [
                        line.split(b"=", 1)[1].strip()
                        for line in browser.read(path).splitlines()
                        if b"=" in line
                        and not line.startswith((b"#", b"trademarkInfo"))
                    ]
                    self.assertEqual(set(values), {b"Nym Browser"}, path)
            about = browser.read(root + "aboutDialog.xhtml")
            self.assertIn(b"Made by CloudWaddie", about)
            self.assertNotIn(b"Mullvad", about)
            bookmarks = browser.read(root + "default-bookmarks.html")
            self.assertIn(b"https://nym.com/", bookmarks)
            self.assertNotIn(b"mullvad", bookmarks.lower())
            self.assertEqual(
                browser.read(
                    "chrome/devtools/skin/images/aboutdebugging-mullvadbrowser-logo.svg"
                ),
                browser.read("chrome/browser/content/branding/about-logo.svg"),
            )
            self.assertEqual(
                browser.read("chrome/browser/skin/classic/browser/sidebar/firefox.svg"),
                browser.read("chrome/browser/content/branding/about-logo.svg"),
            )
            self.assertIn(
                b'pref("browser.startup.homepage", "about:home")',
                browser.read("defaults/preferences/000-mullvad-browser.js"),
            )
        with ZipFile(APP / "omni.ja") as toolkit:
            for path in toolkit.namelist():
                if path.endswith("/toolkit/global/mullvad-browser.ftl"):
                    self.assertNotIn(b"about-mullvad-browser-", toolkit.read(path))
                    self.assertNotIn(b"mullvad-doh-notification-", toolkit.read(path))
        self.assertTrue((APP / "Docs/Licenses/Firefox.txt").is_file())
        self.assertFalse((APP / "icons/updater.png").exists())

    def test_mixnet_settings_are_validated_before_login(self):
        helper = APP / "network/nym-browser-proxy"
        settings = {
            "traffic.message_sending_average_delay": 27,
            "route.entry_country": "GB",
        }
        for profile, valid in [
            (settings, True),
            ({"traffic.secondary_packet_size": "regular"}, False),
            ({"client.disabled_credentials_mode": True}, False),
        ]:
            result = subprocess.check_output(
                [helper, "check-options"], input=json.dumps(profile).encode()
            )
            self.assertEqual(json.loads(result)["error"] is None, valid)
        with subprocess.Popen(
            [sys.executable, APP / "network/route.py", "--settings", "mixnet"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as proc:
            self.assertEqual(json.loads(proc.stdout.readline()), {"account": True})
            proc.stdin.write(
                b'{"client.disabled_credentials_mode":true}\n'
                + b"notaword " * 24
                + b"\n"
            )
            proc.stdin.flush()
            self.assertEqual(json.loads(proc.stdout.readline()), {"error": "settings"})
            self.assertEqual(proc.wait(timeout=5), 0)

    def test_both_modes_require_an_account_without_tun(self):
        network = APP / "network"
        self.assertEqual(
            {p.name for p in network.iterdir() if p.is_file()},
            {"nym-browser-proxy", "route.py", "mixnet.py"},
        )
        binary = (network / "nym-browser-proxy").read_bytes()
        self.assertEqual(
            binary.find(b"/dev/net/tun"), -1, "Unexpected TUN device path in the proxy"
        )
        for mode in ("fast", "mixnet"):
            with subprocess.Popen(
                [sys.executable, network / "route.py", mode],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            ) as proc:
                self.assertEqual(json.loads(proc.stdout.readline()), {"account": True})
                proc.stdin.write(b"notaword " * 24 + b"\n")
                proc.stdin.flush()
                self.assertEqual(
                    json.loads(proc.stdout.readline()), {"error": "invalid"}
                )
                self.assertEqual(proc.wait(timeout=5), 0)
                self.assertEqual(proc.stdout.read(), b"")

    def test_native_settings_and_login(self):
        with ZipFile(APP / "browser/omni.ja") as archive:
            root = "chrome/browser/content/browser/"
            self.assertIn(
                b'view="paneNym"', archive.read(root + "preferences/preferences.xhtml")
            )
            self.assertIn(
                b"nym/settings.mjs", archive.read(root + "preferences/preferences.js")
            )
            home = archive.read(root + "mullvad-browser/aboutMullvadBrowser.html")
            self.assertNotIn(b"guest", home)
            self.assertNotIn(b"<input", home)
            self.assertNotIn(b"warp.svg", archive.read(root + "nym/toolbar.css"))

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
        self.live_route("mixnet")

    @unittest.skipUnless(
        os.getenv("NYM_TEST_LIVE") == "1", "contacts a real Nym gateway"
    )
    def test_live_fast(self):
        self.live_route("fast")

    def live_route(self, mode):
        script = APP / "network/route.py"
        with subprocess.Popen(
            [sys.executable, script, mode],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as proc:
            try:
                self.assertEqual(json.loads(proc.stdout.readline()), {"account": True})
                code = getpass.getpass("NymVPN access code: ")
                proc.stdin.write(code.strip().encode() + b"\n")
                proc.stdin.flush()
                del code
                self.assertEqual(
                    json.loads(proc.stdout.readline()), {"authenticated": True}
                )
                steps = []
                while True:
                    progress = json.loads(proc.stdout.readline())
                    self.assertEqual(set(progress), {"progress"})
                    steps.append(progress["progress"])
                    if steps[-1] == "probe_passed":
                        break
                directory = [
                    "directory_loading",
                    "directory_missing"
                    if mode == "fast" and "directory_missing" in steps
                    else "directory_ready",
                    "route_selecting",
                    "selected" if mode == "mixnet" else "automatic",
                ]
                self.assertEqual([s for s in steps if s in directory], directory)
                self.assertLess(steps.index(directory[-1]), steps.index("verifying"))
                startup = (
                    [
                        "mixnet_building",
                        "mixnet_connecting",
                        *(["gateway_socket"] if "gateway_socket" in steps else []),
                        "mixnet_connected",
                    ]
                    if mode == "mixnet"
                    else [
                        "fast_starting",
                        "fast_registering",
                        "fast_registered",
                        "tunnel_starting",
                        "tunnel_handshake",
                        "tunnel_established",
                    ]
                )
                self.assertEqual(
                    [
                        s
                        for s in steps
                        if s not in directory and s != "directory_pending"
                    ],
                    [
                        "bandwidth_opening",
                        "bandwidth_starting",
                        "bandwidth_waiting",
                        "setup",
                        *startup,
                        "verifying",
                        "socks_opening",
                        *(["socks_retry"] if "socks_retry" in steps else []),
                        "socks_peer",
                        "socks_negotiating",
                        "socks_connecting",
                        "tls_handshake",
                        "http_check",
                        "probe_passed",
                    ],
                )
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
