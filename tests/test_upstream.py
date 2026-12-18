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


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_stable_release(self):
        name = "mullvad-browser-linux-x86_64-16.0.10.tar.xz"
        release = {
            "tag_name": "16.0.10",
            "draft": False,
            "prerelease": False,
            "assets": [
                {"name": name, "browser_download_url": "file:///tmp/untrusted"},
                {"name": name + ".asc"},
            ],
        }
        with patch.object(upstream, "fetch", return_value=json.dumps(release)):
            version, url = upstream.latest()
        self.assertEqual(
            url, f"https://github.com/{upstream.REPO}/releases/download/16.0.10/{name}"
        )
        self.assertGreater(
            upstream.version_number(version), upstream.version_number("16.0.9")
        )
        for invalid in (
            {"draft": True},
            {"prerelease": True},
            {"assets": [{"name": name}]},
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
        with tarfile.open(archive, "w:xz") as tar:
            for name, data in {
                "version.json": b'{"version":"16.0","architecture":"linux-x86_64","channel":"release"}',
                "application.ini": f"[App]\nSourceStamp={stamp}\n".encode(),
            }.items():
                member = tarfile.TarInfo("mullvad-browser/Browser/" + name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
        pins = {"version": "16.0", "mullvad-browser": stamp}
        upstream.verify_bundle(archive, pins)
        for wrong in ({"version": "16.0.1"}, {"mullvad-browser": stamp[:-1]}):
            self.assertRaises(ValueError, upstream.verify_bundle, archive, pins | wrong)

    def test_proposes_only_newer_engine_pins(self):
        path = self.root / "upstream.json"
        original = {
            "browser": {"version": "16.0.9"},
            "downloads": {"engine": {}, "vpn": {"keep": True}},
        }
        path.write_text(json.dumps(original))
        browser = {"version": "16.0.10"}
        engine = {"url": "url", "sha256": "a" * 64}
        with (
            patch.object(upstream, "PINS", path),
            patch.object(upstream, "latest", return_value=("16.0.10", "url")) as latest,
            patch.object(upstream, "browser_pins", return_value=browser),
            patch.object(upstream, "engine_pins", return_value=engine),
            patch("builtins.print"),
        ):
            upstream.check()
            self.assertEqual(json.loads(path.read_text()), original)
            upstream.check(write=True)
            expected = {
                "browser": browser,
                "downloads": {"engine": engine.copy(), "vpn": {"keep": True}},
            }
            upstream.check(write=True)
            engine["sha256"] = "b" * 64
            self.assertRaises(ValueError, upstream.check, write=True)
            latest.return_value = "16.0.9", "url"
            self.assertRaises(ValueError, upstream.check, write=True)
            self.assertEqual(json.loads(path.read_text()), expected)
