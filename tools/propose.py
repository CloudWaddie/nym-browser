import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from tools.upstream import ENGINES, PINS, REPO, release_urls, version_number


def api(path, **body):
    args = ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"]
    if body:
        args.extend(["--method", "POST", "--input", "-"])
    return json.loads(subprocess.check_output(args, input=json.dumps(body).encode()))


def branch(version):
    version_number(version)
    return f"automation/mullvad-browser-{version}"


def already_proposed(head):
    owner = os.environ["GITHUB_REPOSITORY_OWNER"]
    pulls = api(f"pulls?state=all&head={owner}:{head}")
    if pulls:
        print(f"Leaving {pulls[0]['state']} PR {pulls[0]['html_url']} untouched")
    return bool(pulls)


def plan():
    pins = json.loads(PINS.read_text())
    head = branch(pins["browser"]["version"])
    if os.environ["DRY_RUN"] != "true" and already_proposed(head):
        return
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        print(f"update={json.dumps(pins)}", file=output)


def candidate(current, update):
    browser = update["browser"]
    version = browser["version"]
    if version_number(version) <= version_number(current["browser"]["version"]):
        raise ValueError("Expected a newer stable version")
    sources = {"tor-browser", "mullvad-browser", "tor-browser-build"}
    if (
        browser.keys() - {"build"} != sources | {"version", "series"}
        or any(not re.fullmatch("[0-9a-f]{40}", browser[key]) for key in sources)
        or not re.fullmatch(
            r"[0-9]+\.[0-9]+\.[0-9]+esr-[0-9]+\.[0-9]+-[0-9]+-build[0-9]+",
            browser["series"],
        )
        or type(browser.get("build", 1)) is not int
        or browser.get("build", 1) < 1
    ):
        raise ValueError("Invalid browser source pins")
    urls = release_urls(version)
    engines = {}
    for key in ENGINES:
        digest = update["downloads"][key]["sha256"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError(f"Invalid digest for {key}")
        engines[key] = {"url": urls[key], "sha256": digest}
    expected = current | {
        "browser": browser,
        "downloads": current["downloads"] | engines,
    }
    if update != expected:
        raise ValueError("Unexpected change outside the verified pins")
    return json.dumps(expected, indent=2) + "\n"


def updated_tree(parent, content):
    change = {"path": PINS.name, "mode": "100644", "type": "blob", "content": content}
    tree = api(f"git/commits/{parent}")["tree"]["sha"]
    return api("git/trees", base_tree=tree, tree=[change])["sha"]


def check_retry(base, sha, content):
    commit = api(f"git/commits/{sha}")
    if len(commit["parents"]) != 1:
        raise ValueError("Expected a single-parent update")
    parent = commit["parents"][0]["sha"]
    if parent != base and (
        api(f"compare/{parent}...{base}")["status"] != "ahead"
        or api(f"contents/{PINS.name}?ref={parent}")["sha"]
        != api(f"contents/{PINS.name}?ref={base}")["sha"]
    ):
        raise ValueError("Existing branch has a conflicting base; inspect it")
    if commit["tree"]["sha"] != updated_tree(parent, content):
        raise ValueError("Existing branch differs from the tested change; inspect it")


def propose(version, content):
    head = branch(version)
    if already_proposed(head):
        return
    base = os.environ["GITHUB_SHA"]
    default = os.environ["GITHUB_REF_NAME"]
    if api(f"git/ref/heads/{default}")["object"]["sha"] != base:
        raise ValueError("Default branch advanced; start a fresh check")
    title = f"Update Mullvad Browser to {version}"
    ref = f"refs/heads/{head}"
    refs = api(f"git/matching-refs/heads/{head}")
    existing = next((r for r in refs if r["ref"] == ref), None)
    if existing:
        sha = existing["object"]["sha"]
        check_retry(base, sha, content)
    else:
        tree = updated_tree(base, content)
        sha = api("git/commits", message=title, tree=tree, parents=[base])["sha"]
        api("git/refs", ref=ref, sha=sha)
    repo = os.environ["GITHUB_REPOSITORY"]
    run = os.environ["GITHUB_RUN_ID"]
    body = f"""Verified [Mullvad Browser {version}](https://github.com/{REPO}/releases/tag/{version}) signatures, signed SHA-256 checksums and source pins.

[Native builds and tests](https://github.com/{repo}/actions/runs/{run}) passed on Linux x86-64 and ARM64, Windows x64 and both Mac architectures with these pins on {base}.

Review the diff and test routing before merging. Approve PR workflows if prompted. Signing and publishing remain separate manual steps."""
    pull = api("pulls", title=title, body=body, head=head, base=default)
    if pull["head"]["sha"] != sha:
        raise ValueError("Branch changed during PR creation; inspect the PR")
    print(pull["html_url"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("plan", "apply", "propose"))
    action = parser.parse_args().action
    if action == "plan":
        plan()
    else:
        update = json.loads(os.environ["UPDATE"])
        content = candidate(json.loads(PINS.read_text()), update)
        if action == "apply":
            PINS.write_text(content, newline="\n")
        else:
            propose(update["browser"]["version"], content)
