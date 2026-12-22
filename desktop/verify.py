import json
import os
import shutil
import subprocess
import sys
from configparser import ConfigParser
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
from zipfile import ZipFile

from PIL import Image

from build import CONTENT, repack
from desktop.package import ROOT, host


def check_route(command):
    for mode in ("fast", "mixnet"):
        with subprocess.Popen(
            [*command, mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as proc:
            timer = Timer(45, proc.kill)
            timer.start()
            try:
                assert json.loads(proc.stdout.readline()) == {"account": True}
                proc.stdin.write(b"notaword " * 24 + b"\n")
                proc.stdin.flush()
                assert json.loads(proc.stdout.readline()) == {"error": "invalid"}
                assert proc.wait(timeout=10) == 0
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()


def check_sign_in(app, launch, directory, env):
    script = (ROOT / "desktop/check-sign-in.js").read_text(encoding="utf-8")
    repack(
        app / "browser/omni.ja",
        {},
        {CONTENT + "nym/toolbar.js": lambda source: source + "\n" + script},
    )
    subprocess.run(
        [launch, "-headless", "-purgecaches", "about:home"],
        env=env,
        timeout=90,
        check=True,
    )
    root = "NymBrowser" if sys.platform == "win32" else "nym-browser"
    result = (directory / root / "profile" / "sign-in-test.txt").read_text()
    if result != "opened":
        raise RuntimeError(f"Browser failed to open the sign-in form: {result}")
    print("Verified the browser opens the sign-in form through the packaged helper")


def verify(directory):
    target = host()
    if target != os.environ.get("NYM_TARGET", target):
        raise RuntimeError(f"Unexpected build host {target}")
    bundle = directory / "Nym Browser"
    shutil.copytree(ROOT / "dist/nym-browser", bundle, symlinks=True)
    app = bundle / "Browser"
    if sys.platform == "darwin":
        mac = bundle / "Nym Browser.app/Contents"
        app = mac / "Resources"
        launch = mac / "MacOS/nym-browser"
    elif sys.platform == "win32":
        launch = bundle / "nym-browser.exe"
    else:
        launch = bundle / "nym-browser"
    network = app / "network"
    if sys.platform == "linux":
        route = ["/usr/bin/python3", "-E", "-s", network / "route.py"]
        proxy = network / "nym-browser-proxy"
    else:
        ext = ".exe" if sys.platform == "win32" else ""
        route = [network / "nym-route" / ("nym-route" + ext)]
        proxy = network / "nym-route" / ("nym-browser-proxy" + ext)
    with ZipFile(app / "browser/omni.ja") as archive:
        prefs = archive.read("defaults/preferences/000-mullvad-browser.js").decode()
        blocked = "\\\\.\\pipe\\" if sys.platform == "win32" else "file:///dev/null"
        assert f'pref("network.proxy.socks", {json.dumps(blocked)}, locked);' in prefs
        assert 'pref("network.proxy.failover_direct", false, locked);' in prefs
    result = subprocess.check_output(
        [proxy, "check-options"], input=b"{}\n", timeout=30
    )
    assert json.loads(result) == {"error": None}
    check_route(route)
    image = directory / "home.png"
    env = {
        **os.environ,
        "XDG_DATA_HOME": str(directory),
        "LOCALAPPDATA": str(directory),
        "HOME": str(directory),
    }
    subprocess.run(
        [launch, "-headless", "-screenshot", image, "about:home"],
        env=env,
        timeout=90,
        check=True,
    )
    with Image.open(image) as screen:
        pixels = screen.convert("RGB").tobytes()
        if pixels.count(bytes((91, 240, 160))) < 100:
            raise RuntimeError("The Nym login button was not rendered")
    if sys.platform == "linux":
        profile = ConfigParser()
        profile.read(directory / "nym-browser/profile/compatibility.ini")
        app_id, engine_id = (
            profile["Compatibility"]["LastVersion"].rsplit("_", 1)[1].split("/")
        )
        assert app_id != engine_id, (
            "Each Nym build needs its own Gecko startup cache key"
        )
    if sys.platform in ("win32", "linux"):
        check_sign_in(app, launch, directory, env)
    print(
        f"{target}: verified the launcher, login page, locked proxy and both login gates"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        verify(Path(tmp))
