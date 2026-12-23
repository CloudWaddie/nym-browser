import asyncio
import hashlib
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from nacl.signing import SigningKey

from desktop.package import ROOT, host
from updates import native, release, update


async def private_route(frozen, windows):
    observed = []

    async def proxy(reader, writer):
        try:
            assert await reader.readexactly(3) == b"\x05\x01\x00"
            writer.write(b"\x05\x00")
            assert (
                await reader.readexactly(17)
                == b"\x05\x01\x00\x03\x0agithub.com\x01\xbb"
            )
            writer.write(b"\x05\x00\x00\x01" + bytes(6))
            observed.append(await reader.readexactly(2))
        finally:
            writer.close()

    with TemporaryDirectory(prefix="nym-", dir=None if windows else "/tmp") as tmp:
        if windows:
            endpoint = r"\\.\pipe\nym-" + secrets.token_hex(16)
            loop = asyncio.get_running_loop()
            servers = await loop.start_serving_pipe(
                lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader(), proxy),
                endpoint,
            )
        else:
            path = Path(tmp) / "socks"
            endpoint = path.as_uri()
            servers = [await asyncio.start_unix_server(proxy, path)]
        try:
            status = await asyncio.to_thread(
                frozen, "check", endpoint, str(os.getpid()), expected=1
            )
            assert status == "error" and observed == [b"\x16\x03"]
        finally:
            for server in servers:
                server.close()


def verify(directory):
    target = host()
    windows = target == release.WINDOWS
    bundle = directory / "Relocated Nym Browser"
    source = ROOT / "dist/nym-browser"
    shutil.copytree(source, bundle, symlinks=True)
    root = bundle / "Browser" if windows else bundle
    if windows:
        launch = bundle / "nym-browser.exe"
        helper = root / "network/nym-route/nym-route.exe"
        profile = directory / "NymBrowser/profile"
    else:
        contents = root / native.APP / "Contents"
        launch = contents / "MacOS/nym-browser"
        helper = contents / "Resources/network/nym-route/nym-route"
        profile = directory / "Library/Application Support/NymBrowser/profile"
    profile.mkdir(parents=True)
    sentinel = profile / "keep"
    sentinel.write_bytes(b"fixture")
    env = {**os.environ, "HOME": str(directory), "LOCALAPPDATA": str(directory)}
    key = SigningKey.generate()
    current = {
        "platform": target,
        "version": 6,
        "key": bytes(key.verify_key).hex(),
    }
    marker = root / update.NATIVE_RELEASE
    marker.write_text(json.dumps(current))
    next_release = {**current, "version": 7}
    archive, manifest, signature = update.asset_names(target)
    assets = directory / "latest"
    assets.mkdir()
    release.write_archive(assets / archive, source, target, next_release)
    with (assets / archive).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()

    def metadata(version):
        data = json.dumps(
            {
                "platform": target,
                "version": version,
                "sha256": digest,
                "size": (assets / archive).stat().st_size,
            }
        ).encode()
        (assets / manifest).write_bytes(data)
        (assets / signature).write_bytes(key.sign(data).signature)

    requests = []

    def fixture(route, path, limit):
        requests.append(path.name)
        shutil.copyfile(assets / path.name, path)

    def local(action):
        return native.run(root, target, [action, "offline", "1"], fixture)["status"]

    def frozen(*args, expected=0):
        result = subprocess.run(
            [helper, "update", *args],
            env=env,
            check=False,
            capture_output=True,
            timeout=90,
        )
        assert result.returncode == expected, (
            result.returncode,
            result.stdout,
            result.stderr,
        )
        if not result.stdout:
            raise RuntimeError(f"Frozen updater returned no status: {result.stderr!r}")
        return json.loads(result.stdout)["status"]

    metadata(6)
    assert local("check") == "current"
    assert requests == [manifest, signature]
    metadata(7)
    assert local("check") == "available"
    assert archive not in requests
    assert frozen("check", "not-a-private-route", "1", expected=1) == "error"
    asyncio.run(private_route(frozen, windows))
    pending = root / update.PENDING
    pending.mkdir()
    shutil.copyfile(assets / manifest, pending / manifest)
    (pending / signature).write_bytes(bytes(64))
    assert frozen("apply", expected=1) == "error"
    assert not pending.exists() and json.loads(marker.read_bytes()) == current
    pending.mkdir()
    for name in (manifest, signature):
        shutil.copyfile(assets / name, pending / name)
    (pending / archive).write_bytes(b"truncated")
    assert frozen("apply", expected=1) == "error"
    assert not pending.exists() and json.loads(marker.read_bytes()) == current
    (root / update.DOWNLOAD).mkdir()
    assert local("stage") == "staged"
    assert frozen("check", "offline", "1") == "staged"
    if windows:
        import msvcrt

        with (bundle / ".nym-running").open("w+b") as guard:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            competing = subprocess.run(
                [launch, "-headless", "-version"], env=env, timeout=30, check=False
            )
            assert (
                competing.returncode != 0 and json.loads(marker.read_bytes()) == current
            )
        root.rename(bundle / ".nym-backup")
    image = directory / "updated.png"
    subprocess.run(
        [launch, "--nym-restart", "-headless", "-screenshot", image, "about:home"],
        env=env,
        check=True,
        timeout=180,
    )
    assert image.is_file() and sentinel.read_bytes() == b"fixture"
    assert json.loads(marker.read_bytes()) == next_release
    assert not pending.exists() and frozen("apply") == "current"
    if not windows:
        subprocess.run(
            ["codesign", "--verify", "--deep", "--strict", root / native.APP],
            check=True,
        )
    print(
        f"{target}: verified offline signed update, rejection, recovery, relaunch and profile"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        verify(Path(tmp).resolve())
