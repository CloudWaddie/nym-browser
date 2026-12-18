# /// script
# requires-python = ">=3.12"
# dependencies = ["cairosvg==2.8.2"]
# ///
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from browser.settings import add_settings
from proxy.prepare import prepare

ROOT = Path(__file__).resolve().parent
UI = ROOT / "browser"
CACHE = ROOT / ".cache"
OUTPUT = ROOT / "dist/nym-browser"
PINS = json.loads((ROOT / "upstream.json").read_text())
CONTENT = "chrome/browser/content/browser/"
BRAND = "chrome/browser/content/branding/"
ACTORS = "moz-src/browser/components/mullvad-browser/"
PROJECT = "https://github.com/CloudWaddie/nym-browser"


def download(name):
    item = PINS["downloads"][name]
    target = CACHE / Path(item["url"]).name
    if not target.exists():
        print("Downloading", target.name, flush=True)
        with (
            urlopen(item["url"], timeout=120) as src,
            target.with_suffix(".part").open("wb") as out,
        ):
            shutil.copyfileobj(src, out)
        target.with_suffix(".part").replace(target)
    with target.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != item["sha256"]:
            raise ValueError(f"Checksum mismatch: {target}")
    return target


def sources():
    pins = PINS["browser"]
    for name in ("tor-browser", "mullvad-browser", "tor-browser-build"):
        tag = (
            f"{name}-{pins['series']}"
            if name != "tor-browser-build"
            else f"mb-{pins['version']}-build{pins.get('build', 1)}"
        )
        path = CACHE / tag
        if not path.exists():
            url = f"https://gitlab.torproject.org/tpo/applications/{name}.git"
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--filter=blob:none",
                    "--no-checkout",
                    "--depth=1",
                    "-b",
                    tag,
                    url,
                    path,
                ],
                check=True,
            )
        head = subprocess.check_output(
            ["git", "-C", path, "rev-parse", "HEAD^{commit}"], text=True
        )
        if head.strip() != pins[name]:
            raise ValueError(f"Unexpected commit for {tag}")
        print(path)


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Upstream changed: expected exactly one {old!r}")
    return text.replace(old, new)


def repack(path, files, edits):
    with (
        ZipFile(path) as src,
        ZipFile(path.with_suffix(".new"), "w", ZIP_DEFLATED) as out,
    ):
        missing = edits.keys() - set(src.namelist())
        if missing:
            raise ValueError(f"Missing upstream files: {missing}")
        for name in src.namelist():
            if name in files or name.startswith("jsloader/"):
                continue
            data = src.read(name)
            if name in edits:
                data = edits[name](data.decode()).encode()
            out.writestr(name, data)
        for name, data in files.items():
            out.writestr(name, data)
    path.with_suffix(".new").replace(path)


def about_dialog(text):
    start = text.index('<description class="text-blurb" id="mullvadBrowserDesc"')
    end = (
        text.index("/>", text.index('data-l10n-id="mullvad-about-feedback2"', start))
        + 2
    )
    text = text[:start] + (UI / "about.xml").read_text() + text[end:]
    return replace(
        text, "https://mullvad.net/en/help/privacy-policy/", "https://nym.com/privacy"
    )


def branding(text):
    return (
        re.sub(
            r"trademarkInfo = .*", "trademarkInfo = Independent community build.", text
        )
        .replace("Mullvad Browser", "Nym Browser")
        .replace("-vendor-short-name = Mullvad", "-vendor-short-name = Nym Browser")
    )


def browser_prefs(text):
    start = text.index("// mullvad-browser#19:")
    end = text.index("// mullvad-browser#87:")
    text = text[:start] + (UI / "network.js").read_text() + "\n" + text[end:]
    return re.sub(r"https://mullvad\.net/[^\" ]+", PROJECT, text)


def browser_window(text):
    text = replace(
        text,
        "</head>",
        '<link rel="stylesheet" href="chrome://browser/content/nym/toolbar.css" />\n</head>',
    )
    popup = '<popupset id="mainPopupSet">'
    text = replace(text, popup, popup + (UI / "route-panel.xml").read_text())
    for anchor, fragment in (
        ('<box id="identity-icon-box"', "route-icon.xml"),
        ('<toolbaritem id="PanelUI-button"', "switch.xml"),
    ):
        text = replace(text, anchor, (UI / fragment).read_text() + anchor)
    return text


def overlay(app):
    import cairosvg

    icon = (UI / "art/nym.svg").read_bytes()
    icons = app / "browser/chrome/icons/default"
    (icons / "about-logo.svg").write_bytes(icon)
    files = {
        BRAND + "about-logo.svg": icon,
        BRAND + "about-wordmark.svg": (UI / "wordmark.svg").read_bytes(),
    }
    for size in (16, 32, 48, 64, 128, 192, 256, 384):
        png = cairosvg.svg2png(bytestring=icon, output_width=size, output_height=size)
        if size in (192, 384):
            files[
                BRAND + ("about-logo.png" if size == 192 else "about-logo@2x.png")
            ] = png
        else:
            files[BRAND + f"icon{size}.png"] = png
            (icons / f"default{size}.png").write_bytes(png)
    toolkit = {
        ACTORS + f"AboutMullvadBrowser{side}.sys.mjs": (
            UI / f"{side}.sys.mjs"
        ).read_bytes()
        for side in ("Parent", "Child")
    }
    toolkit["modules/Nym.sys.mjs"] = (UI / "Nym.sys.mjs").read_bytes()
    toolkit["chrome/toolkit/skin/classic/global/icons/mullvadbrowser.png"] = files[
        BRAND + "icon64.png"
    ]
    repack(
        app / "omni.ja",
        toolkit,
        {
            "localization/en-US/toolkit/neterror/certError.ftl": lambda s: replace(
                s,
                "The proxy server is refusing connections",
                "Your Nym route is offline",
            ),
            "localization/en-US/toolkit/neterror/netError.ftl": lambda s: replace(
                s,
                "Contact your network administrator to make sure the proxy server is working.",
                "Open the Nym button in the toolbar to connect, then try this page again.",
            ),
            "moz-src/browser/components/DesktopActorRegistry.sys.mjs": lambda s: (
                replace(
                    s,
                    'AboutMullvadBrowserChild.sys.mjs",\n      events: {',
                    'AboutMullvadBrowserChild.sys.mjs",\n      events: {\n        click: { capture: true },',
                )
            ),
        },
    )
    for asset in (UI / "art").iterdir():
        files[CONTENT + "nym/" + asset.name] = asset.read_bytes()
    for ext in ("js", "html", "css"):
        files[CONTENT + "mullvad-browser/aboutMullvadBrowser." + ext] = (
            UI / f"home.{ext}"
        ).read_bytes()
    for name in ("toolbar.js", "toolbar.css"):
        files[CONTENT + "nym/" + name] = (UI / name).read_bytes()
    edits = {
        CONTENT + "browser.xhtml": browser_window,
        CONTENT + "browser-main.js": lambda s: replace(
            s, "mullvadDoHNotification.js", "nym/toolbar.js"
        ),
        CONTENT + "aboutDialog.xhtml": about_dialog,
        CONTENT + "utilityOverlay.js": lambda s: replace(
            s, "https://mullvad.net/en/help/tag/mullvad-browser/", PROJECT
        ),
        BRAND + "aboutDialog.css": lambda s: replace(s, "#0b2138", "#101414"),
        "defaults/preferences/000-mullvad-browser.js": browser_prefs,
        "defaults/preferences/firefox-branding.js": lambda s: re.sub(
            r'https://(?:mullvad.net|github.com/mullvad)/[^"]+', PROJECT, s
        ),
    }
    archive = app / "browser/omni.ja"
    with ZipFile(archive) as src:
        for name in src.namelist():
            if name.endswith(
                (
                    "/branding/brand.ftl",
                    "/branding/brand.properties",
                    "/branding/mullvad-about-wordmark-en.ftl",
                )
            ):
                edits[name] = branding
            if re.search(
                r"/(?:torconnect|torcircuit|onionservices|abouttor)/", name.lower()
            ):
                raise ValueError(f"Unexpected Tor component: {name}")
    add_settings(files, edits, CONTENT, replace, app / "omni.ja")
    repack(archive, files, edits)


def build_proxy():
    prepare(download, CACHE)
    subprocess.run(
        [
            "cargo",
            "build",
            "--locked",
            "--release",
            "--manifest-path",
            ROOT / "proxy/Cargo.toml",
            "--target-dir",
            CACHE / "target",
        ],
        check=True,
    )
    return CACHE / "target/release/nym-browser-proxy"


def assemble(target):
    proxy = build_proxy()
    with tarfile.open(download("engine")) as src:
        src.extractall(target, filter="data")
    bundle = target / "mullvad-browser"
    app = bundle / "Browser"
    ini = (app / "application.ini").read_text()
    if f"SourceStamp={PINS['browser']['mullvad-browser']}" not in ini:
        raise ValueError("Release does not match pinned source")
    ini = (
        ini.split("[AppUpdate]")[0]
        .replace("MullvadBrowser", "NymBrowser")
        .replace("Mullvad Browser", "Nym Browser")
    )
    (app / "browser/application.ini").write_text(
        ini.replace("Vendor=Mullvad", "Vendor=NymBrowser")
    )
    (
        app / "distribution/extensions/{d19a89b9-76c1-4a61-bcd4-49e8de916403}.xpi"
    ).unlink()
    (app / "distribution/policies.json").write_text(
        '{"policies":{"DisableAppUpdate":true}}'
    )
    for path in (
        "application.ini",
        "updater",
        "updater.ini",
        "start-mullvad-browser",
        "start-mullvad-browser.desktop",
    ):
        (app / path).unlink()
    (bundle / "start-mullvad-browser.desktop").unlink()
    (app / "mullvadbrowser.real").rename(app / "nym-bin")
    (app / "mullvadbrowser").unlink()
    overlay(app)
    network = app / "network"
    shutil.copytree(
        ROOT / "network", network, ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copy(proxy, network)
    shutil.copy(ROOT / "updates/update.py", bundle)
    (bundle / "update.py").chmod(0o755)
    for name in ("nym-browser", "LICENSE", "README.md", "upstream.json"):
        shutil.copy(ROOT / name, bundle)
    (bundle / "nym-browser").chmod(0o755)
    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)
    bundle.rename(OUTPUT)
    print(OUTPUT / "nym-browser")


if __name__ == "__main__":
    CACHE.mkdir(exist_ok=True)
    if sys.argv[1:] == ["sources"]:
        sources()
    elif not sys.argv[1:]:
        OUTPUT.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=OUTPUT.parent) as stage:
            assemble(Path(stage))
    else:
        sys.exit("Usage: uv run build.py [sources]")
