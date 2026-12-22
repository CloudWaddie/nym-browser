import argparse
import configparser
import hashlib
import json
import re
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

PINS = Path(__file__).resolve().parents[1] / "upstream.json"
REPO = "mullvad/mullvad-browser"
TOR = "https://gitlab.torproject.org/tpo/applications"
KEY = (
    "https://openpgpkey.torproject.org/.well-known/openpgpkey/"
    "torproject.org/hu/kounek7zrdx745qydx6p59t9mqjpuhdf"
)
PRIMARY = "EF6E286DDA85EA2A4BA7DE684E2C6E8793298290"
SIGNER = "022DA248432D2A0E0F54E65E316C1FACD62D07D9"
ENGINES = {
    "engine": ("linux-x86_64", "tar.xz"),
    "engine-linux-aarch64": ("linux-aarch64", "tar.xz"),
    "engine-windows-x86_64": ("windows-x86_64", "exe"),
    "engine-macos": ("macos", "dmg"),
}


def fetch(url, output=None):
    args = ["curl", "-q", "-fsSL", "--proto", "=https", "--max-time", "180"]
    if output:
        args.extend(["--output", output])
    limit = 512 * 1024 * 1024 if output else 1024 * 1024
    return subprocess.check_output([*args, "--max-filesize", str(limit), url])


def version_number(version):
    if not re.fullmatch(
        r"[1-9][0-9]{0,2}\.(?:0|[1-9][0-9]?)(?:\.[1-9][0-9]?)?", version
    ):
        raise ValueError("Expected a stable browser version")
    return tuple(map(int, version.split(".")))


def release_urls(version):
    version_number(version)
    names = {
        key: f"mullvad-browser-{platform}-{version}.{extension}"
        for key, (platform, extension) in ENGINES.items()
    }
    names["checksums"] = "sha256sums-signed-build.txt"
    base = f"https://github.com/{REPO}/releases/download/{version}"
    return {key: f"{base}/{name}" for key, name in names.items()}


def latest():
    release = json.loads(fetch(f"https://api.github.com/repos/{REPO}/releases/latest"))
    if release["draft"] is not False or release["prerelease"] is not False:
        raise ValueError("Expected a published stable release")
    version = release["tag_name"]
    urls = release_urls(version)
    assets = [asset["name"] for asset in release["assets"]]
    for url in urls.values():
        name = url.rsplit("/", 1)[1]
        if assets.count(name) != 1 or assets.count(name + ".asc") != 1:
            raise ValueError(f"Missing or ambiguous {name} or signature")
    return version, urls


def peeled(repo, pattern):
    refs = subprocess.check_output(
        ["git", "ls-remote", "--tags", f"{TOR}/{repo}.git", pattern + "^{}"],
        text=True,
        timeout=90,
    )
    tags = re.findall(r"^([0-9a-f]{40})\trefs/tags/(\S+)\^\{\}$", refs, re.MULTILINE)
    return {tag: commit for commit, tag in tags}


def series_from_config(config):
    def field(name, pattern):
        matches = re.findall(rf"^  {name}: (.+)$", config, re.MULTILINE)
        if len(matches) != 1 or not re.fullmatch(pattern, matches[0]):
            raise ValueError(f"Unexpected upstream {name}")
        return matches[0].strip("'")

    firefox = field("firefox_platform_version", r"'[0-9]+\.[0-9]+\.[0-9]+'")
    series = field("browser_series", r"'[0-9]+\.[0-9]+'")
    rebase = field("browser_rebase", r"[0-9]+")
    build = field("browser_build", r"[0-9]+")
    return f"{firefox}esr-{series}-{rebase}-build{build}"


def browser_pins(version):
    prefix = f"mb-{version}-build"
    builds = {
        int(tag[len(prefix) :]): commit
        for tag, commit in peeled("tor-browser-build", prefix + "*").items()
        if re.fullmatch(re.escape(prefix) + r"[1-9][0-9]*", tag)
    }
    if not builds:
        raise ValueError("Missing annotated Mullvad build tag")
    build = max(builds)
    commit = builds[build]
    url = f"{TOR}/tor-browser-build/-/raw/{commit}/projects/firefox/config"
    series = series_from_config(fetch(url).decode())
    pins = {"version": version, "series": series}
    for repo in ("tor-browser", "mullvad-browser"):
        tag = f"{repo}-{series}"
        pins[repo] = peeled(repo, tag)[tag]
    pins["tor-browser-build"] = commit
    if build != 1:
        pins["build"] = build
    return pins


def verify_signature(archive, signature):
    gpg = ["gpg", "--no-options", "--batch", "--homedir", archive.parent]
    subprocess.run(
        [*gpg, "--import"], input=fetch(KEY), capture_output=True, check=True
    )
    result = subprocess.run(
        [*gpg, "--status-fd=1", "--verify", signature, archive],
        capture_output=True,
        check=True,
    )
    status = result.stdout.decode().splitlines()
    good = [line for line in status if line.startswith("[GNUPG:] GOODSIG ")]
    valid = [line.split() for line in status if line.startswith("[GNUPG:] VALIDSIG ")]
    if (
        len(good) != 1
        or len(valid) != 1
        or (valid[0][2], valid[0][-1]) != (SIGNER, PRIMARY)
    ):
        raise ValueError("Expected the Tor Browser Developers signing key and subkey")


def verify_bundle(archive, pins, platform):
    root = "mullvad-browser/Browser/"
    with tarfile.open(archive, "r:xz") as tar:

        def read(name):
            member = tar.getmember(root + name)
            if not member.isfile() or member.size > 65536:
                raise ValueError(f"Unexpected {name} in release")
            return tar.extractfile(member).read().decode()

        release = json.loads(read("version.json"))
        if (release["version"], release["architecture"], release["channel"]) != (
            pins["version"],
            platform,
            "release",
        ):
            raise ValueError("Wrong release, platform or channel")
        ini = configparser.ConfigParser(interpolation=None)
        ini.read_string(read("application.ini"))
        if ini["App"]["SourceStamp"] != pins["mullvad-browser"]:
            raise ValueError("Release does not match the Mullvad source tag")


def download_signed(url, directory):
    archive = directory / url.rsplit("/", 1)[1]
    signature = directory / (archive.name + ".asc")
    signature.write_bytes(fetch(url + ".asc"))
    fetch(url, archive)
    verify_signature(archive, signature)
    return archive


def signed_checksums(path):
    sums = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (\S+)", line)
        if not match or match[2] in sums:
            raise ValueError("Malformed or duplicate signed checksum")
        sums[match[2]] = match[1]
    return sums


def engine_pins(urls, browser):
    engines = {}
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        sums = signed_checksums(download_signed(urls["checksums"], directory))
        for key, (platform, extension) in ENGINES.items():
            archive = download_signed(urls[key], directory)
            with archive.open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
            if sums.get(archive.name) != digest:
                raise ValueError(f"Wrong signed checksum for {archive.name}")
            if extension == "tar.xz":
                verify_bundle(archive, browser, platform)
            engines[key] = {"url": urls[key], "sha256": digest}
    return engines


def check(write=False):
    pins = json.loads(PINS.read_text())
    current = pins["browser"]["version"]
    version, urls = latest()
    if version_number(version) < version_number(current):
        raise ValueError("Refusing to downgrade the browser")
    browser = browser_pins(version)
    engines = engine_pins(urls, browser)
    for key, engine in engines.items():
        print(f"Verified Mullvad Browser {version} {key}: {engine['sha256']}")
    if version == current:
        if pins["browser"] != browser or any(
            pins["downloads"].get(key) != engine for key, engine in engines.items()
        ):
            raise ValueError("Published release differs from existing pins")
        print("Already up to date")
        return
    pins["browser"] = browser
    pins["downloads"].update(engines)
    print(json.dumps(browser, indent=2))
    if write:
        PINS.write_text(json.dumps(pins, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Verify the latest stable Mullvad Browser"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="update upstream.json")
    mode.add_argument("--dry-run", action="store_true", help="check only (default)")
    check(parser.parse_args().write)
