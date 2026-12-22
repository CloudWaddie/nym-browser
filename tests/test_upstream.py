import hashlib
import io
import json
import subprocess
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import upstream

CONFIG = b"""var:
  firefox_platform_version: '153.9.0'
  browser_series: '16.0'
  browser_rebase: 1
  browser_build: 2
"""
NAMES = {
    "engine": "mullvad-browser-linux-x86_64-16.0.10.tar.xz",
    "engine-linux-aarch64": "mullvad-browser-linux-aarch64-16.0.10.tar.xz",
    "engine-windows-x86_64": "mullvad-browser-windows-x86_64-16.0.10.exe",
    "engine-macos": "mullvad-browser-macos-16.0.10.dmg",
    "checksums": "sha256sums-signed-build.txt",
}
BASE = f"https://github.com/{upstream.REPO}/releases/download/16.0.10"
URLS = {key: f"{BASE}/{name}" for key, name in NAMES.items()}


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_stable_release(self):
        release = {
            "tag_name": "16.0.10",
            "draft": False,
            "prerelease": False,
            "assets": [
                {"name": name + suffix, "browser_download_url": "file:///tmp/untrusted"}
                for name in NAMES.values()
                for suffix in ("", ".asc")
            ],
        }
        with patch.object(upstream, "fetch", return_value=json.dumps(release)):
            version, urls = upstream.latest()
        self.assertEqual(urls, URLS)
        self.assertGreater(
            upstream.version_number(version), upstream.version_number("16.0.9")
        )
        for invalid in (
            {"draft": True},
            {"prerelease": True},
            {"assets": release["assets"] * 2},
            {"assets": [{"name": NAMES["engine"]}]},
            {"tag_name": "16.0a1"},
            {"tag_name": "16.0.10\nother=value"},
            {"tag_name": "../../bad"},
        ):
            with (
                self.subTest(invalid=invalid),
                patch.object(
                    upstream, "fetch", return_value=json.dumps(release | invalid)
                ),
            ):
                self.assertRaises(ValueError, upstream.latest)
        for missing in release["assets"]:
            assets = [asset for asset in release["assets"] if asset != missing]
            with (
                self.subTest(missing=missing["name"]),
                patch.object(
                    upstream,
                    "fetch",
                    return_value=json.dumps(release | {"assets": assets}),
                ),
            ):
                self.assertRaises(ValueError, upstream.latest)

    def test_source_tags(self):
        series = "153.9.0esr-16.0-1-build2"
        refs = [
            (
                f"{'a' * 40}\trefs/tags/mb-16.0-build2^{{}}\n"
                f"{'b' * 40}\trefs/tags/mb-16.0-build10^{{}}\n"
                f"{'c' * 40}\trefs/tags/mb-16.0-build11\n"
            ),
            f"{'d' * 40}\trefs/tags/tor-browser-{series}^{{}}\n",
            f"{'e' * 40}\trefs/tags/mullvad-browser-{series}^{{}}\n",
        ]
        with (
            patch.object(upstream, "fetch", return_value=CONFIG) as fetch,
            patch.object(subprocess, "check_output", side_effect=refs),
        ):
            pins = upstream.browser_pins("16.0")
        self.assertEqual(pins["build"], 10)
        self.assertEqual(pins["tor-browser-build"], "b" * 40)
        self.assertEqual(pins["tor-browser"], "d" * 40)
        self.assertEqual(pins["mullvad-browser"], "e" * 40)
        self.assertIn(f"/{'b' * 40}/projects/firefox/config", fetch.call_args.args[0])
        for line in (
            "  browser_build: 1\n  browser_build: 2",
            "  browser_build: $(false)",
        ):
            with self.assertRaises(ValueError):
                upstream.series_from_config(
                    CONFIG.decode().replace("  browser_build: 2", line)
                )

    def test_requires_good_signature_and_both_fingerprints(self):
        archive = self.root / "browser.tar.xz"
        good = b"[GNUPG:] GOODSIG 0123456789ABCDEF Test\n"
        valid = f"[GNUPG:] VALIDSIG {upstream.SIGNER} ... {upstream.PRIMARY}\n".encode()
        with (
            patch.object(upstream, "fetch", return_value=b"key"),
            patch.object(subprocess, "run") as run,
        ):
            run.return_value.stdout = good + valid
            upstream.verify_signature(archive, "browser.asc")
            self.assertTrue(run.call_args.kwargs["check"])
            self.assertEqual(
                run.call_args.args[0][-3:], ["--verify", "browser.asc", archive]
            )
            for status in (
                valid,
                good,
                good + valid.replace(upstream.PRIMARY.encode(), b"bad"),
                good + valid.replace(upstream.SIGNER.encode(), b"bad"),
            ):
                run.return_value.stdout = status
                self.assertRaises(
                    ValueError, upstream.verify_signature, archive, "browser.asc"
                )

    def test_signed_bundle_matches_pins(self):
        archive = self.root / "browser.tar.xz"
        stamp = "a" * 40
        pins = {"version": "16.0", "mullvad-browser": stamp}
        for platform in ("linux-x86_64", "linux-aarch64"):
            release = {
                "version": "16.0",
                "architecture": platform,
                "channel": "release",
            }
            with tarfile.open(archive, "w:xz") as tar:
                for name, data in {
                    "version.json": json.dumps(release).encode(),
                    "application.ini": f"[App]\nSourceStamp={stamp}\n".encode(),
                }.items():
                    member = tarfile.TarInfo("mullvad-browser/Browser/" + name)
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
            upstream.verify_bundle(archive, pins, platform)
            for wrong in ({"version": "16.0.1"}, {"mullvad-browser": stamp[:-1]}):
                with self.assertRaises(ValueError):
                    upstream.verify_bundle(archive, pins | wrong, platform)
            other = "linux-aarch64" if platform == "linux-x86_64" else "linux-x86_64"
            with self.assertRaises(ValueError):
                upstream.verify_bundle(archive, pins, other)

    def test_checks_each_signature_and_signed_checksum(self):
        files = {url: key.encode() for key, url in URLS.items() if key != "checksums"}
        engines = {
            key: {"url": url, "sha256": hashlib.sha256(files[url]).hexdigest()}
            for key, url in URLS.items()
            if key != "checksums"
        }
        files[URLS["checksums"]] = "".join(
            f"{item['sha256']}  {NAMES[key]}\n" for key, item in engines.items()
        ).encode()

        def fetch(url, output=None):
            if output is None:
                self.assertTrue(url.endswith(".asc"))
                return url.encode()
            output.write_bytes(files[url])

        def verify(archive, signature):
            self.assertEqual(
                signature.read_bytes(), f"{BASE}/{archive.name}.asc".encode()
            )

        browser = {"version": "16.0.10"}
        with (
            patch.object(upstream, "fetch", side_effect=fetch),
            patch.object(upstream, "verify_signature", side_effect=verify) as signed,
            patch.object(upstream, "verify_bundle") as bundle,
        ):
            self.assertEqual(upstream.engine_pins(URLS, browser), engines)
            self.assertCountEqual(
                [call.args[0].name for call in signed.call_args_list], NAMES.values()
            )
            self.assertCountEqual(
                [(call.args[0].name, *call.args[1:]) for call in bundle.call_args_list],
                [
                    (NAMES["engine"], browser, "linux-x86_64"),
                    (NAMES["engine-linux-aarch64"], browser, "linux-aarch64"),
                ],
            )
            for key in engines:
                with (
                    self.subTest(key=key),
                    patch.dict(files, {URLS[key]: b"wrong release"}),
                    self.assertRaisesRegex(ValueError, "signed checksum"),
                ):
                    upstream.engine_pins(URLS, browser)

    def test_ambiguous_or_malformed_checksum_list(self):
        path = self.root / NAMES["checksums"]
        name = NAMES["engine"]
        for item in ("b" * 64, "a" * 64, "invalid"):
            with self.subTest(item=item):
                path.write_text(f"{'a' * 64}  {name}\n{item}  {name}\n")
                with self.assertRaises(ValueError):
                    upstream.signed_checksums(path)

    def test_proposes_only_newer_engine_pins(self):
        path = self.root / "upstream.json"
        original = {
            "browser": {"version": "16.0.9"},
            "downloads": {"engine": {}, "vpn": {"keep": True}},
        }
        path.write_text(json.dumps(original))
        browser = {"version": "16.0.10"}
        engines = {
            key: {"url": url, "sha256": "a" * 64}
            for key, url in URLS.items()
            if key != "checksums"
        }
        with (
            patch.object(upstream, "PINS", path),
            patch.object(upstream, "latest", return_value=("16.0.10", URLS)) as latest,
            patch.object(upstream, "browser_pins", return_value=browser),
            patch.object(upstream, "engine_pins", return_value=engines) as verify,
            patch("builtins.print"),
        ):
            upstream.check()
            self.assertEqual(json.loads(path.read_text()), original)
            verify.side_effect = ValueError("Invalid signature")
            self.assertRaises(ValueError, upstream.check, write=True)
            self.assertEqual(json.loads(path.read_text()), original)
            verify.side_effect = None
            upstream.check(write=True)
            expected = {
                "browser": browser,
                "downloads": {**engines, "vpn": {"keep": True}},
            }
            upstream.check(write=True)
            for key, engine in engines.items():
                with self.subTest(key=key), patch.dict(engine, sha256="b" * 64):
                    self.assertRaises(ValueError, upstream.check, write=True)
            latest.return_value = "16.0.9", URLS
            self.assertRaises(ValueError, upstream.check, write=True)
            self.assertEqual(json.loads(path.read_text()), expected)
