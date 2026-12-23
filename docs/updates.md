# Signed Nym Browser releases

`uv run build.py` produces an **unsigned development directory**. It has no
release key and does not check for or install updates. Only an independently
verified Nym release should be used to bootstrap automatic checks. There
is no stock browser update path, key override or unsigned update option.

## GitHub Actions

Open **Actions → Build and release Nym Browser → Run workflow** on `main`.
Enter a new positive integer version (`1` for the first release). Leave
**Publish approved platforms as a prerelease, then mark the complete set Latest**
unchecked for a dry run.
This builds and tests all five targets on native runners, rehearses signing
with a temporary key and saves `unsigned-<platform>` artifacts for three
days. No tag or release is created.

### Configure publishing once

The signing key determines which updates existing installations will accept.
Choose either an Actions key or [offline signing](#offline-signing) before
your first release. Actions signing trusts the protected job and its runner
with the private key. Do not upload an existing offline key to GitHub.

1. Create a `release` environment under **Settings → Environments**. Restrict
   deployments to `main` and require CloudWaddie as reviewer. Protect changes
   to `main`, especially `.github/` and `updates/`. Incremental uploads require
   mutable GitHub releases; a published immutable prerelease cannot accept
   more assets.
2. On a trusted machine outside the checkout, create a dedicated Ed25519 key
   in a new private directory. Back it up securely. Set the environment secret
   `NYM_RELEASE_KEY` to the unencrypted PEM and the environment variable
   `NYM_RELEASE_KEY_SHA256` to the lowercase SHA-256 of the public DER:

   ```sh
   umask 077
   openssl genpkey -algorithm ED25519 -out signing.pem
   openssl pkey -in signing.pem -pubout -out public.pem
   gh secret set NYM_RELEASE_KEY --repo CloudWaddie/nym-browser --env release < signing.pem
   fingerprint=$(openssl pkey -pubin -in public.pem -outform DER | sha256sum | cut -d' ' -f1)
   gh variable set NYM_RELEASE_KEY_SHA256 --repo CloudWaddie/nym-browser --env release --body "$fingerprint"
   ```

3. Distribute `public.pem` and its fingerprint independently so users can
   verify their first installation. Never include `signing.pem` in the repo,
   build, release assets or logs.

Keep the key scoped to `release`. GitHub requires the publishing caller to
[pass the secret by name](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows#using-inputs-and-secrets-in-a-reusable-workflow)
even when it exists only in that environment. The protected signer resolves
it after approval. Neither the nested build workflow nor the dry run receives it.

### Publish

Run the workflow with publishing checked. Each platform that passes its native
checks independently requests approval for the protected `release` environment.
Review the tested commit and platform before approving. **Allow for up to five
approvals**, plus any retries. A queued macOS build does not hold up Linux or
Windows. Only the protected upload jobs queue behind one another, so simultaneous
finishes cannot replace a pending upload or race to create the tag.

A fresh Ubuntu runner downloads that job's artifact by ID, checks its digest,
the default branch head, existing tags and releases, and the key fingerprint.
If a stable release exists, its signed manifest must verify under the same key
and have a lower version. The first approved signer creates `vN` at the tested
commit as a public **in progress** prerelease. Each signer adds only its own
archive, manifest and signature. Wait for all three before verifying a download.
**Latest** and automatic updates stay on the previous stable version. The last
signer checks the exact set of 15 uploaded files, all five signed manifests and
the sizes and SHA-256 digests reported by GitHub before promoting that same
release. No extra approval is needed for promotion. Pushes and merges never
publish.

If a target fails, the other downloads remain available as a prerelease. Use
**Re-run failed jobs** on the original run while artifacts are retained and
`main` still points at the same commit. A retry can add missing files, but
never overwrites an existing download. A different run, changed build, moved
tag or branch, conflicting upload, or newer release requires investigation
and a higher version. Do not manually promote a partial release or recycle its
number. Publishing runs are serialized; finish or cancel an abandoned run
before starting the next one.

## Offline signing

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
different builds of the same target with the same number. Example for one
target of release 1:

```sh
python3 updates/release.py --platform linux-x86_64 --bundle dist/nym-browser \
  --key /offline/nym/signing.pem --version 1 --output dist/release-1
```

The output directory must not exist. The signer signs the exact manifest
bytes and verifies its signature. It embeds the public key and release number
in `release.json` on Linux, `Browser/nym-release.json` on Windows or
`nym-release.json` beside the Mac app, without modifying the signed `.app`.
The input stays unsigned. Discard output if any command fails.

For all five targets, put the five `unsigned-<platform>.tar.gz` files in
`builds/` on the Linux signing machine and run `python3 -m updates.release_set
--version 1 --key /offline/nym/signing.pem`. After the first release, also
pass `--previous DIR` pointing at the last Linux x86-64 manifest and signature.
After source, license and release review, attach the 15 files from `release/`
to the same GitHub release in `CloudWaddie/nym-browser`.

Mark the complete stable release as latest. Never upload the private key.
The tool neither publishes nor contacts GitHub.

## First installation

Download the archive, its manifest and the matching `<manifest>.sig` from
the same release. Linux x86-64 retains the original updater filenames.

| Platform | Archive | Manifest |
| --- | --- | --- |
| `linux-x86_64` | `nym-browser-linux-x86_64.tar.gz` | `manifest.json` |
| `linux-aarch64` | `nym-browser-linux-aarch64.tar.gz` | `manifest-linux-aarch64.json` |
| `windows-x86_64` | `nym-browser-windows-x86_64.zip` | `manifest-windows-x86_64.json` |
| `macos-x86_64` | `nym-browser-macos-x86_64.tar.gz` | `manifest-macos-x86_64.json` |
| `macos-aarch64` | `nym-browser-macos-aarch64.tar.gz` | `manifest-macos-aarch64.json` |

Obtain an independently authenticated public key.
In a fresh user-owned directory, check the key fingerprint against the one
obtained independently, **not** a value supplied with the download:

```sh
openssl pkey -pubin -in public.pem -outform DER | sha256sum
```

Then verify before extracting. These examples use a POSIX shell, OpenSSL 3
and Python 3.12+. Change `platform` to match the table. Check the signed release number against the
expected current release; a valid signature alone does not prove freshness.

```sh
set -e
export platform=linux-x86_64
manifest="manifest-$platform.json"
if [ "$platform" = linux-x86_64 ]; then manifest=manifest.json; fi
export manifest
openssl pkeyutl -verify -pubin -inkey public.pem -rawin \
  -in "$manifest" -sigfile "$manifest.sig"
python3 - <<'PY'
import hashlib, json, os, pathlib
platform = os.environ["platform"]
data = json.loads(pathlib.Path(os.environ["manifest"]).read_bytes())
ext = "zip" if platform == "windows-x86_64" else "tar.gz"
archive = pathlib.Path(f"nym-browser-{platform}.{ext}")
with archive.open("rb") as f:
    digest = hashlib.file_digest(f, "sha256").hexdigest()
if (data["platform"], data["size"], data["sha256"]) != (platform, archive.stat().st_size, digest):
    raise SystemExit("Unexpected platform, archive size or digest")
print("Verified Nym release", data["version"])
PY
```

Extract the entire archive into a fresh directory and use the
[launcher for your platform](../README.md#build-and-run). The release
signature is independent of OS publisher verification: the Windows build
does not have an Authenticode signature from this project, and the Mac
application is ad-hoc signed, not notarized. Your OS may block it.
**Windows and macOS v5 and earlier need one manual upgrade.** Their signed
archives have external manifests but no built-in updater or release marker.
Verify the first stable release with this feature, close the browser, and
use the entire newly extracted folder. Never merge files into a running
copy, move only the `.app`, or fabricate an update marker. Existing Linux
installations already support signed updates.

## Automatic updates and recovery

Linux requires Python 3.12+, OpenSSL 3, curl 8.4+ with UnixSockets, `flock`,
and a filesystem supporting `renameat2(RENAME_EXCHANGE)`. Windows and macOS
bundle their own updater in the route helper. The entire application
directory is replaceable. Keep it in a trusted writable parent directory,
not in a shared writable location. Keep the profile and all personal files
outside the bundle. Allow space for both a compressed and extracted copy.

* After the browser verifies a Mixnet or Fast route, it checks automatically.
  It uses only that route's private Unix SOCKS socket or Windows named pipe,
  with remote DNS and HTTPS-only redirects. The native helper checks the
  proxy process ID on each connection. It gets the platform-specific
  manifest and signature from
  `https://github.com/CloudWaddie/nym-browser/releases/latest/download/`.
  A manually installed in-progress build recognizes its previous signed
  stable version as normal during checks, never as a downgrade to install.
  Once Latest catches up, that exception is removed.
  The exit may observe the destination, timing and traffic volume. Downloads
  use Nym bandwidth. A failed check never falls back to a direct connection.
* While connected, the browser checks every six hours, or after 15 minutes
  if a check or download fails. **Settings → Nym → Check for updates**
  runs the same check immediately. Disconnecting or switching modes cancels
  the old route's timer and any in-flight check or download. The browser
  checks again when it verifies the next route.
* When a newer signed release is available, the browser notifies you.
  Select **Download** in the notification or **Download update** in **Settings → Nym**
  to stage it. Only this action downloads the archive. It
  rechecks signed metadata and stages only a newer release matching the
  signed size and digest. Interrupted `.nym-download` data is removed on
  the next run. Downloads never start or retry without your click.
* Once an update is ready, checks stop and Settings shows the new release
  number. Select **Restart to install** in the banner or Settings on Windows
  and macOS, or quit and reopen with the launcher. On Linux, quit and reopen
  using `./nym-browser`. No download or restart is forced.
* On Linux, the launcher locks the signed bundle for the browser's lifetime and runs
  `update.py apply` before entering `Browser/`. Updater operations separately
  lock `release.json`. Apply is offline: it rechecks the `.nym-update`
  signature, version, size and digest, extracts files and directories only,
  checks the new key and version, then exchanges directories atomically.
  Exit 10 tells the launcher to reopen the new launcher and lock. The old
  bundle and staged files are removed together. A rejected update leaves
  the existing bundle runnable; retry later or verify a fresh installation.
* Windows and macOS recheck the signature, platform, newer version, size and
  SHA-256 offline before extracting. The new marker must match the installed
  key and signed version. The updater does not elevate, change OS security
  settings, or modify `%LOCALAPPDATA%\NymBrowser` or
  `~/Library/Application Support/NymBrowser`.
* On Windows, the small outer `nym-browser.exe` bootstrap stays in place.
  It waits for the previous launcher to release the installation lock and
  for the verification helper to exit. Only then does it rename `Browser`
  to `.nym-backup` and move `.nym-next` into place. It retries busy files,
  restores the old directory on a failed move or process launch, and recovers
  an interrupted first rename on next launch. If files remain in use, close
  other copies and reopen. Keep the original bootstrap with its folder;
  replacing the bootstrap itself requires a separately verified manual install.
* On macOS, use a dedicated user-owned writable folder outside App
  Translocation. The updater checks the extracted app with `codesign --verify
  --deep --strict`, preserves folder and app quarantine attributes, and
  requires Gatekeeper assessment for a quarantined replacement. It swaps the
  complete folder atomically with `renamex_np(RENAME_SWAP)`. If permissions,
  extra files, the filesystem, or macOS policy prevent the swap, use a fresh
  verified installation. Do not remove quarantine or disable Gatekeeper.

If needed, with the browser and updater closed, delete only `.nym-download`
and `.nym-update` inside the application directory (`Browser` on Windows)
to discard a download. Do not edit or copy release markers. Signatures
protect against substituted releases, not a compromised signing key,
malicious local software, or a server withholding a newer release.
