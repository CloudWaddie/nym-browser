# Signed Nym Browser releases (Linux x86-64)

`uv run build.py` produces an **unsigned development directory**. It has no
release key and does not check for or install updates. Only an independently
verified Nym release should be used to bootstrap automatic checks. There
is no stock browser update path, key override or unsigned update option.

## Maintainer: create a release

Use a dedicated offline Ed25519 key. Keep it outside the checkout, build
directory and release assets. Once, on the offline signing machine:

```sh
umask 077
mkdir -p /offline/nym
openssl genpkey -algorithm ED25519 -aes-256-cbc -out /offline/nym/signing.pem
openssl pkey -in /offline/nym/signing.pem -pubout -out /offline/nym/public.pem
openssl pkey -pubin -in /offline/nym/public.pem -outform DER | sha256sum
```

Distribute `public.pem` and authenticate its SHA-256 fingerprint over an
independent trusted channel. Back up the private key offline. Losing the
key or replacing it requires users to bootstrap trust again.

Build and test the reviewed source as described in the README. Bring the
clean, never-launched `dist/nym-browser` and reviewed `updates/` scripts to
the offline machine. Use a **new, strictly increasing integer** for every
release on this key, independent of upstream version numbers. Never sign
different builds with the same number. Example for release 1:

```sh
python3 updates/release.py --bundle dist/nym-browser \
  --key /offline/nym/signing.pem --version 1 --output dist/release-1
```

The output directory must not exist. The signer derives the public key,
adds it and the release number as `nym-browser/release.json` **only in the
archive**, signs the exact manifest bytes, and verifies its signature.
The input stays unsigned. Discard output if any command fails. After
source, license and release review, attach exactly these three generated
assets to the same GitHub release in `CloudWaddie/nym-browser`:

* `nym-browser-linux-x86_64.tar.gz`
* `manifest.json` (platform, version, byte size, SHA-256)
* `manifest.json.sig` (raw detached Ed25519 signature)

Mark the complete stable release as latest. Never upload the private key.
The tool neither publishes nor contacts GitHub.

## First installation

Obtain all three assets and an independently authenticated public key.
In a fresh user-owned directory, check the key fingerprint against the one
obtained independently, **not** a value supplied with the download:

```sh
openssl pkey -pubin -in public.pem -outform DER | sha256sum
```

Then verify before extracting. Check the signed release number against the
expected current release; a valid signature alone does not prove freshness.

```sh
set -e
openssl pkeyutl -verify -pubin -inkey public.pem -rawin \
  -in manifest.json -sigfile manifest.json.sig
python3 - <<'PY'
import hashlib, json, pathlib
data = json.loads(pathlib.Path("manifest.json").read_bytes())
archive = pathlib.Path("nym-browser-linux-x86_64.tar.gz")
with archive.open("rb") as f:
    digest = hashlib.file_digest(f, "sha256").hexdigest()
if (data["platform"], data["size"], data["sha256"]) != ("linux-x86_64", archive.stat().st_size, digest):
    raise SystemExit("Unexpected platform, archive size or digest")
print("Verified Nym release", data["version"])
PY
```

```sh
tar -xzf nym-browser-linux-x86_64.tar.gz
./nym-browser/nym-browser
```

## Runtime and recovery

Use Python 3.12+, OpenSSL 3, curl 8.4+ with UnixSockets, `flock`, and a
filesystem supporting `renameat2(RENAME_EXCHANGE)`. The entire application
directory is replaceable. Keep it in a trusted writable parent directory,
not in a shared writable location. Keep the profile and all personal files
outside the bundle. Allow space for both a compressed and extracted copy.

* After the browser verifies a Mixnet or Fast route, it runs `update.py check`
  automatically. It uses only that route's private Unix SOCKS socket, with
  remote DNS and HTTPS-only redirects. It gets the manifest and signature from
  `https://github.com/CloudWaddie/nym-browser/releases/latest/download/`.
  The exit may observe the destination, timing and traffic volume. Downloads
  use Nym bandwidth. A failed check never falls back to a direct connection.
* While connected, the browser checks every six hours, or after 15 minutes
  if a check or download fails. **Settings → Nym → Check for updates**
  runs the same check immediately. Disconnecting or switching modes cancels
  the old route's timer and any in-flight check or download. The browser
  checks again when it verifies the next route.
* When a newer signed release is available, the browser notifies you.
  Select **Download** in the notification or **Download update** in **Settings → Nym**
  to run `update.py stage`. Only this action downloads the archive. It
  rechecks signed metadata and stages only a newer release matching the
  signed size and digest. Interrupted `.nym-download` data is removed on
  the next run. Downloads never start or retry without your click.
* Once an update is ready, checks stop and Settings shows the new release
  number. Quit and reopen the browser using `./nym-browser` to install it.
  The browser never restarts itself.
* The launcher locks the signed bundle for the browser's lifetime and runs
  `update.py apply` before entering `Browser/`. Updater operations separately
  lock `release.json`. Apply is offline: it rechecks the `.nym-update`
  signature, version, size and digest, extracts files and directories only,
  checks the new key and version, then exchanges directories atomically.
  Exit 10 tells the launcher to reopen the new launcher and lock. The old
  bundle and staged files are removed together. A rejected update leaves
  the existing bundle runnable; retry later or verify a fresh installation.

If needed, with the browser and updater closed, delete only `.nym-download`
and `.nym-update` inside the application directory to discard a download.
Do not edit `release.json` or copy it to a development build. Signatures
protect against substituted releases, not a compromised signing key,
malicious local software, or a server withholding a newer release.
