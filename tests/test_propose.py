import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

from tools import propose

VERSION = "16.0.10"
HEAD = f"automation/mullvad-browser-{VERSION}"
PULLS = f"pulls?state=all&head=owner:{HEAD}"
REF = f"refs/heads/{HEAD}"
CURRENT = {"browser": {"version": "16.0.9"}, "downloads": {"vpn": {"keep": True}}}
UPDATE = {
    "browser": {
        "version": VERSION,
        "series": "153.9.0esr-16.0-1-build2",
        "tor-browser": "a" * 40,
        "mullvad-browser": "b" * 40,
        "tor-browser-build": "c" * 40,
    },
    "downloads": CURRENT["downloads"]
    | {
        key: {"url": url, "sha256": "a" * 64}
        for key, url in propose.release_urls(VERSION).items()
        if key != "checksums"
    },
}
CONTENT = json.dumps(UPDATE, indent=2) + "\n"


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                GITHUB_REPOSITORY="owner/browser",
                GITHUB_REPOSITORY_OWNER="owner",
                GITHUB_REF_NAME="main",
                GITHUB_SHA="base",
                GITHUB_RUN_ID="123",
                DRY_RUN="false",
            )
        )
        self.responses = {
            PULLS: [],
            "git/ref/heads/main": {"object": {"sha": "base"}},
            f"git/matching-refs/heads/{HEAD}": [],
            "git/commits/base": {"tree": {"sha": "original"}},
            "git/trees": {"sha": "verified"},
            "git/commits": {"sha": "tip"},
            "git/refs": {},
            "pulls": {"head": {"sha": "tip"}, "html_url": "PR"},
        }
        self.api = self.enterContext(
            patch.object(
                propose, "api", side_effect=lambda path, **kwargs: self.responses[path]
            )
        )

    def test_only_complete_stable_engine_changes(self):
        self.assertEqual(propose.candidate(CURRENT, UPDATE), CONTENT)
        for section, change in (
            ("browser", {"version": "16.0.9"}),
            ("browser", {"version": "17.0a1"}),
            ("browser", {"tor-browser": "not a commit"}),
            ("browser", {"build": -1}),
            ("downloads", {"vpn": {}}),
            ("downloads", {"engine": {"url": "file:///bad", "sha256": "a" * 64}}),
            ("downloads", {"engine": UPDATE["downloads"]["engine"] | {"sha256": ""}}),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                update = deepcopy(UPDATE)
                update[section].update(change)
                propose.candidate(CURRENT, update)
        for key in propose.ENGINES:
            update = deepcopy(UPDATE)
            del update["downloads"][key]
            with self.assertRaises(KeyError):
                propose.candidate(CURRENT, update)

    def test_closed_or_open_pr_suppresses_rebuild_and_write_but_not_dry_run(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        output = root / "output"
        pins = root / "upstream.json"
        pins.write_text(CONTENT)
        self.enterContext(patch.object(propose, "PINS", pins))
        self.enterContext(patch.dict(os.environ, GITHUB_OUTPUT=str(output)))
        for state in ("open", "closed"):
            self.responses[PULLS] = [{"state": state, "html_url": "PR"}]
            propose.plan()
            propose.propose(VERSION, CONTENT)
            self.assertFalse(output.exists())
        with patch.dict(os.environ, DRY_RUN="true"):
            propose.plan()
        self.assertEqual(self.api.call_args_list, [call(PULLS)] * 4)
        self.assertEqual(output.read_text(), f"update={json.dumps(UPDATE)}\n")

    def test_create_only_one_file_on_tested_base(self):
        propose.propose(VERSION, CONTENT)
        writes = [(args[0], body) for args, body in self.api.call_args_list if body]
        self.assertEqual(
            [path for path, _ in writes],
            ["git/trees", "git/commits", "git/refs", "pulls"],
        )
        self.assertEqual(writes[0][1]["base_tree"], "original")
        (change,) = writes[0][1]["tree"]
        self.assertEqual(change["path"], "upstream.json")
        self.assertEqual(change["content"], CONTENT)
        self.assertEqual(writes[1][1]["parents"], ["base"])
        self.assertEqual(writes[2][1], {"ref": REF, "sha": "tip"})
        self.assertEqual(writes[3][1]["head"], HEAD)
        self.assertEqual(writes[3][1]["base"], "main")
        self.assertIn("actions/runs/123", writes[3][1]["body"])

    def test_no_write_after_default_branch_moves(self):
        self.responses["git/ref/heads/main"]["object"]["sha"] = "different"
        with self.assertRaises(ValueError):
            propose.propose(VERSION, CONTENT)
        self.assertFalse(any(c.kwargs for c in self.api.call_args_list))

    def test_retry_after_branch_creation_never_replaces_a_ref(self):
        self.responses[f"git/matching-refs/heads/{HEAD}"] = [
            {"ref": REF, "object": {"sha": "tip"}}
        ]
        self.responses["git/commits/tip"] = {
            "tree": {"sha": "verified"},
            "parents": [{"sha": "old"}],
        }
        self.responses["git/commits/old"] = {"tree": {"sha": "earlier"}}
        self.responses["compare/old...base"] = {"status": "ahead"}
        self.responses["contents/upstream.json?ref=base"] = {"sha": "pins"}
        self.responses["contents/upstream.json?ref=old"] = {"sha": "pins"}
        propose.propose(VERSION, CONTENT)
        self.assertEqual(self.api.call_args.args, ("pulls",))
        for path, change in (
            ("git/commits/tip", {"tree": {"sha": "human edit"}}),
            ("git/commits/tip", {"parents": []}),
            ("compare/old...base", {"status": "diverged"}),
            ("contents/upstream.json?ref=base", {"sha": "different"}),
        ):
            with (
                self.subTest(change=change),
                patch.dict(self.responses[path], change),
                self.assertRaises(ValueError),
            ):
                propose.propose(VERSION, CONTENT)
        paths = [c.args[0] for c in self.api.call_args_list]
        self.assertEqual(paths.count("pulls"), 1)
        self.assertNotIn("git/refs", paths)
        self.assertNotIn("git/commits", paths)
