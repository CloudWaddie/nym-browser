# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pillow==12.2.0",
#   "resvg-py==0.5.0",
#   "pyinstaller==6.22.3; sys_platform != 'linux'",
#   "certifi==2026.11.20; sys_platform != 'linux'",
#   "cryptography==51.0.1; sys_platform != 'linux'",
# ]
# ///
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from browser.settings import add_settings
from desktop import package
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


def repack(path, files, edits, remove=()):
    with (
        ZipFile(path) as src,
        ZipFile(path.with_suffix(".new"), "w", ZIP_DEFLATED) as out,
    ):
        missing = (edits.keys() | set(remove)) - set(src.namelist())
        if missing:
            raise ValueError(f"Missing upstream files: {missing}")
        for name in src.namelist():
            if name in files or name in remove or name.startswith("jsloader/"):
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
    text = replace(text, "mullvadBrowserDesc", "nymBrowserDesc")
    return replace(
        text, "https://mullvad.net/en/help/privacy-policy/", "https://nym.com/privacy"
    )


def branding(text):
    text = re.sub(
        r"trademarkInfo = .*", "trademarkInfo = Independent community build.", text
    )
    return re.sub(
        r"(?m)^((?:-brand-[\w-]+|-vendor-short-name|brand\w+Name|mullvad-about-wordmark-en)\s*=\s*).+$",
        r"\g<1>Nym Browser",
        text,
    )


def toolkit_strings(text):
    return re.sub(
        r"(?m)^(?:about-mullvad-browser-[\w-]+|mullvad-about-(?:desc|feedback2|readMore)|mullvad-doh-notification-[\w-]+) =.*(?:\n[ \t]+.*)*",
        "",
        text,
    )


def toolbar_placements(text):
    text = replace(
        text,
        '      "urlbar-container",',
        '      "nym-route",\n      "urlbar-container",',
    )
    return replace(
        text,
        "    this.updateForMullvadBrowser();",
        """    this.updateForMullvadBrowser();
    const nav = gSavedState?.placements[CustomizableUI.AREA_NAVBAR];
    if (nav?.includes("urlbar-container") && !nav.includes("nym-route")) {
      nav.splice(nav.indexOf("urlbar-container"), 0, "nym-route");
    }""",
    )


def default_bookmarks(text):
    start = text.index('<dt><a href="https://mullvad.net/"')
    end = text.index("</dt>", start) + len("</dt>")
    return text[:start] + '<dt><a href="https://nym.com/">Nym</a></dt>' + text[end:]


def migrate_bookmark(text):
    anchor = "      let idleTime = BOOKMARKS_BACKUP_IDLE_TIME_SEC;"
    migration = (UI / "migrate-bookmark.mjs").read_text()
    return replace(text, anchor, indent(migration, "      ") + anchor)


def search_notification(text):
    start = text.index("details?.removedMullvadLeta")
    end = text.index('supportPage: "search-engine-removal"', start)
    return text[:start] + "{ " + text[end:]


def browser_prefs(text, windows=False):
    start = text.index("// mullvad-browser#19:")
    end = text.index("// mullvad-browser#87:")
    text = text[:start] + (UI / "network.js").read_text() + "\n" + text[end:]
    text = replace(text, '"about:mullvad-browser"', '"about:home"')
    if windows:
        text = replace(text, '"file:///dev/null"', json.dumps("\\\\.\\pipe\\"))
    return re.sub(r"https://mullvad\.net/[^\" ]+", PROJECT, text)


def browser_window(text):
    text = replace(
        text,
        "</head>",
        '<link rel="stylesheet" href="chrome://browser/content/nym/toolbar.css" />\n'
        '<link rel="stylesheet" href="chrome://browser/content/nym/onboarding.css" />\n'
        '<script src="chrome://browser/content/nym/elapsed.js"></script>\n'
        '<script src="chrome://browser/content/nym/login.js"></script>\n</head>',
    )
    text = replace(
        text, "</html:body>", (UI / "login.xml").read_text() + "</html:body>"
    )
    popup = '<popupset id="mainPopupSet">'
    text = replace(text, popup, popup + (UI / "route-panel.xml").read_text())
    for anchor, fragment in (
        ('<toolbaritem id="urlbar-container"', "route-icon.xml"),
        ('<toolbaritem id="PanelUI-button"', "switch.xml"),
    ):
        text = replace(text, anchor, (UI / fragment).read_text() + anchor)
    return text


def overlay(app, platform):
    import resvg_py
    from PIL import Image

    icon = (UI / "art/nym.svg").read_bytes()
    icons = app / "browser/chrome/icons/default"
    if icons.is_dir():
        (icons / "about-logo.svg").write_bytes(icon)
    files = {
        BRAND + "about-logo.svg": icon,
        BRAND + "about-wordmark.svg": (UI / "wordmark.svg").read_bytes(),
        "chrome/browser/skin/classic/browser/sidebar/firefox.svg": icon,
        "chrome/devtools/skin/images/aboutdebugging-mullvadbrowser-logo.svg": icon,
    }
    for size in (16, 32, 48, 64, 128, 192, 256, 384):
        png = resvg_py.svg_to_bytes(svg_string=icon.decode(), width=size, height=size)
        if size in (192, 384):
            files[
                BRAND + ("about-logo.png" if size == 192 else "about-logo@2x.png")
            ] = png
        else:
            files[BRAND + f"icon{size}.png"] = png
            if icons.is_dir():
                (icons / f"default{size}.png").write_bytes(png)
    files[BRAND + "about.png"] = files[BRAND + "about-logo.png"]
    document = io.BytesIO()
    with Image.open(io.BytesIO(files[BRAND + "icon256.png"])) as image:
        image.save(document, format="ICO")
    files[BRAND + "document.ico"] = document.getvalue()
    toolkit = {
        ACTORS + f"AboutMullvadBrowser{side}.sys.mjs": (
            UI / f"{side}.sys.mjs"
        ).read_bytes()
        for side in ("Parent", "Child")
    }
    for name in ("NymMotion.sys.mjs", "Nym.sys.mjs", "NymUpdateUI.sys.mjs"):
        toolkit["modules/" + name] = (UI / name).read_bytes()
    toolkit["chrome/toolkit/skin/classic/global/icons/mullvadbrowser.png"] = files[
        BRAND + "icon64.png"
    ]
    with ZipFile(app / "omni.ja") as src:
        for name in src.namelist():
            if name.endswith("/toolkit/global/mullvad-browser.ftl"):
                toolkit[name] = toolkit_strings(src.read(name).decode()).encode()
    repack(
        app / "omni.ja",
        toolkit,
        {
            "modules/AppConstants.sys.mjs": lambda s: (
                s.replace('"Mullvad Browser"', '"Nym Browser"')
                .replace('"MullvadBrowser"', '"NymBrowser"')
                .replace('"mullvadbrowser"', '"nym-browser"')
            ),
            "modules/LoginHelper.sys.mjs": lambda s: replace(
                s, "in Mullvad Browser.", "in Nym Browser."
            ),
            "modules/AboutPagesUtils.sys.mjs": lambda s: replace(
                s, "if (!result) {", 'if (!result || result[1] === "mullvad-browser") {'
            ),
            "moz-src/browser/components/customizableui/CustomizableUI.sys.mjs": toolbar_placements,
            "moz-src/browser/components/places/PlacesBrowserStartup.sys.mjs": migrate_bookmark,
            "moz-src/browser/components/search/SearchUIUtils.sys.mjs": search_notification,
            "localization/en-US/toolkit/neterror/certError.ftl": lambda s: replace(
                s,
                "The proxy server is refusing connections",
                "Your Nym route is offline",
            ),
            "localization/en-US/toolkit/neterror/netError.ftl": lambda s: replace(
                s,
                "Contact your network administrator to make sure the proxy server is working.",
                "Connect in Nym Settings, then try this page again.",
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
    with tarfile.open(download("vpn")) as source:
        for member in source:
            if re.fullmatch(
                r"[^/]+/nym-vpn-app/public/flags/[a-z]{2}\.svg", member.name
            ):
                files[CONTENT + "nym/flags/" + Path(member.name).name] = (
                    source.extractfile(member).read()
                )
    files[CONTENT + "mullvad-browser/aboutMullvadBrowser.html"] = (
        UI / "home.html"
    ).read_bytes()
    for name in (
        "connection-worker.js",
        "elapsed.js",
        "toolbar.js",
        "toolbar.css",
        "home.js",
        "sky.js",
        "home.css",
        "login.js",
        "onboarding.css",
    ):
        files[CONTENT + "nym/" + name] = (UI / name).read_bytes()
    edits = {
        CONTENT + "browser.xhtml": browser_window,
        CONTENT + "browser-main.js": lambda s: replace(
            s, "mullvadDoHNotification.js", "nym/toolbar.js"
        ),
        CONTENT + "aboutDialog.xhtml": about_dialog,
        CONTENT + "default-bookmarks.html": default_bookmarks,
        "modules/HomePage.sys.mjs": lambda s: replace(
            s, '"about:mullvad-browser"', '"about:home"'
        ),
        "modules/BrowserContentHandler.sys.mjs": lambda s: s.replace(
            '"about:mullvad-browser"', '"about:home"'
        ),
        CONTENT + "utilityOverlay.js": lambda s: replace(
            s, "https://mullvad.net/en/help/tag/mullvad-browser/", PROJECT
        ),
        BRAND + "aboutDialog.css": lambda s: (
            replace(s, "#0b2138", "#101414")
            + "\n#updateDeck, #updateIcon, #releasenotes { display: none !important; }\n"
        ),
        "defaults/preferences/000-mullvad-browser.js": lambda s: browser_prefs(
            s, platform == "windows-x86_64"
        ),
        "defaults/preferences/firefox-branding.js": lambda s: re.sub(
            r'https://(?:mullvad.net|github.com/mullvad)/[^"]+',
            PROJECT + "/releases",
            s,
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
    repack(
        archive,
        files,
        edits,
        (
            CONTENT + "mullvadDoHNotification.js",
            CONTENT + "mullvad-browser/aboutMullvadBrowser.css",
            CONTENT + "mullvad-browser/aboutMullvadBrowser.js",
            BRAND + "mullvad-branding.css",
        ),
    )
    return {path: files[BRAND + path] for path in ("document.ico", "about-logo@2x.png")}


def build_proxy():
    prepare(download, CACHE)
    if os.environ.get("NYM_VERIFY_CARGO_CACHE") == "true":
        from tools.cargo_cache import restore_source_times

        restore_source_times(ROOT)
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
    return (
        CACHE
        / "target/release"
        / ("nym-browser-proxy.exe" if sys.platform == "win32" else "nym-browser-proxy")
    )


def assemble(target):
    name = package.host()
    print(f"Building {name}", flush=True)
    proxy = build_proxy()
    bundle, app = package.unpack(target, download, name)
    version = json.loads((app / "version.json").read_text())
    platform = "macos" if name.startswith("macos-") else name
    if (version["architecture"], version["version"], version["channel"]) != (
        platform,
        PINS["browser"]["version"],
        "release",
    ):
        raise ValueError("Unexpected engine version, platform or channel")
    ini = (app / "application.ini").read_text()
    if f"SourceStamp={PINS['browser']['mullvad-browser']}" not in ini:
        raise ValueError("Release does not match pinned source")
    ini = (
        ini.split("[AppUpdate]")[0]
        .replace("MullvadBrowser", "NymBrowser")
        .replace("Mullvad Browser", "Nym Browser")
    )
    build_id = re.search(r"^BuildID=\d{14}$", ini, re.MULTILINE)
    if not build_id:
        raise ValueError("Missing application build ID")
    ini = replace(ini, build_id[0], datetime.now(UTC).strftime("BuildID=%Y%m%d%H%M%S"))
    (app / "browser/application.ini").write_text(
        ini.replace("Vendor=Mullvad", "Vendor=NymBrowser")
    )
    (
        app / "distribution/extensions/{d19a89b9-76c1-4a61-bcd4-49e8de916403}.xpi"
    ).unlink()
    (app / "distribution/policies.json").write_text(
        '{"policies":{"DisableAppUpdate":true}}'
    )
    for path in ("application.ini", "precomplete", "removed-files", "updater.ini"):
        (app / path).unlink()
    docs = app / "MullvadBrowser/Docs"
    (docs / "ChangeLog.txt").unlink()
    docs.rename(app / "Docs")
    (app / "MullvadBrowser").rmdir()
    icons = overlay(app, name)
    package.install(bundle, app, proxy, name, icons)
    docs = app / "Docs" if name == "windows-x86_64" else bundle
    for path in ("LICENSE", "README.md", "upstream.json"):
        shutil.copy(ROOT / path, docs)
    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)
    bundle.rename(OUTPUT)
    print(OUTPUT)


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
