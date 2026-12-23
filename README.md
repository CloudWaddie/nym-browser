# Nym Browser

Nym Browser routes browser traffic through the [Nym network](https://nym.com/)
without changing how other applications connect. It uses a hardened Firefox
base and a private SOCKS proxy. It does not connect to Tor.

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/switching.png">
  <img src="docs/media/switching.gif" alt="Switching to Fast draws an arc across the new tab. Switching back to Mixnet brings up waves of light." width="608">
</picture>

*Recorded in the Linux browser. The demos use a sample access code and simulated connections and gateway locations.*

This is an independent development build, not an official Nym release.
It has not been audited. Both modes require an active
NymVPN subscription. End-to-end testing with a paid account is still pending.

## Build and run

Build on the target operating system and CPU. The first build downloads the
pinned browser engine and compiles the Rust proxy. The portable application
is the entire `dist/nym-browser/` directory.

| Host | Target | Launch from `dist/nym-browser/` |
| --- | --- | --- |
| Windows 10 or later | `windows-x86_64` | `nym-browser.exe` |
| macOS 15 or later, Apple Silicon | `macos-aarch64` | `Nym Browser.app` |
| macOS 15 or later, Intel | `macos-x86_64` | `Nym Browser.app` |
| Linux, Intel or AMD | `linux-x86_64` | `./nym-browser` |
| Linux, ARM64 | `linux-aarch64` | `./nym-browser` |

Install [uv](https://docs.astral.sh/uv/), stable [Rust](https://rustup.rs/),
a C/C++ toolchain and CMake. On Linux, install pkg-config, the Firefox
desktop dependencies and Python 3.12+ at `/usr/bin/python3`. On Windows use
the MSVC toolchain and put 7-Zip on `PATH`. On macOS use the Xcode command
line tools. The Windows and Mac builds bundle the route supervisor and do
not require a system Python at runtime.

```sh
uv run --python 3.12 build.py
```

Close the browser before rebuilding. Neither mode needs administrator
privileges, a system service, network namespaces or a TUN device.
See [release verification](docs/updates.md#first-installation) for downloads.

## Connect

Select **Log in with NymVPN**, type or paste your 24-word access code into
the browser's sign-in screen, then select **Log in and connect**. The
first login registers a device on your subscription. By default, your
code stays in memory only until you log out or quit.

Turn on **Remember me on this device** before logging in to save an
encrypted copy of the code after successful authentication. Choose a
unique local unlock password (at least 12 characters) and keep your
24 words safe. The browser still starts offline. Select **Connect** and
enter your password to unlock and verify your account again. If you
forget the password, choose **Forget login and enter access code** on
the unlock screen. This deletes the saved copy; there’s no password reset.

**Disconnect** blocks browsing but keeps you logged in. In **Settings → Nym**,
**Forget login** deletes the saved copy without ending your current session.
**Log out** ends the session and deletes any saved login. Neither action
removes the device from your NymVPN account.

While connecting, the status shows what the browser is doing. After ten
seconds, it also shows the time elapsed since the attempt began.
Select **View log** while connecting, on the waiting page or
in the route panel. The same log is in **Settings → Nym → Connection log →
View log**. It shows the last 64 events, including bandwidth, gateway,
SOCKS and verification steps. Times are relative to the attempt, not clock
times. A wait counter shows how long it’s been since the last event, not a
percentage or a prediction. The log uses fixed messages, not raw network
or account data. **Copy log** copies only those lines and any current wait
to the clipboard. The browser keeps the log in memory across retries and
disconnects. **Clear log**, logging
out or quitting removes it, but does not erase copies already on the clipboard.

<p>
  <img src="docs/media/welcome.png" alt="Nym Browser welcome screen with the Log in with NymVPN button" width="49%">
  <img src="docs/media/login.png" alt="Sign-in screen with a masked example code and all 24 words counted" width="49%">
</p>

Once the route is ready, the new tab shows the active mode. Select
**Connected via Mixnet** or **Connected via Fast** to inspect the route.
The search box focuses the browser’s address bar. The wallpaper is bundled
with the browser, so opening a tab doesn’t fetch it from the network.

<img src="docs/media/new-tab.png" alt="Nym Browser new tab with an aurora over a mountain valley, search and a simulated Mixnet connection" width="872">

While connecting, the address bar pulses green and light flows across the
waiting page. A still outline replaces the pulse when motion is off.
Browsing stays blocked until the route is verified.
The first connection in a profile shows the full animation. On later
launches, the first connection uses a short version. The particle wave
or spiral keeps moving until verification finishes. If the route is
ready sooner, the animation ends early. You can browse immediately.
**Skip** or **Esc** skips just the animation;
**Don’t show again** turns off decorative Nym motion across windows.
Use **Settings → Nym → Appearance** to turn animations back on or replay
the full sequence without changing your connection.

On the new tab, a light behind the left ridge reflects down the river
after connection. A successful **New exit** lights the right ridge.
Fast forms a single arch; Mixnet opens into curtains of light. Hidden tabs
stop animating and pick up the same sky when you return. Reduced motion,
limited CPU or memory, unavailable hardware acceleration or poor frame
pacing keep the original still wallpaper instead.

<details>
<summary>First connection: retry an incorrect code and connect to Mixnet</summary>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/first-connection.png">
  <img src="docs/media/first-connection.gif" alt="After an incorrect code, Enter code again returns to sign-in. On success, a point of light opens into a curved tunnel and waves of particles fold into the address bar." width="608" loading="lazy">
</picture>

</details>

<details>
<summary>Later launches: the short connection animation</summary>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/later-launch.png">
  <img src="docs/media/later-launch.gif" alt="A short curved warp lights up the address bar as the connected new tab appears." width="640" loading="lazy">
</picture>

</details>

<details>
<summary>Living Aurora: see the valley light up on connection and exit change</summary>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/living-aurora.png">
  <img src="docs/media/living-aurora.gif" alt="Light rises behind the left peak, reflects around the bends of the river, then appears behind the right peak after New exit succeeds." width="608" loading="lazy">
</picture>

</details>

| Mode | Route |
| --- | --- |
| Mixnet (defaults) | A TLS entry gateway, three mix layers and a Network Requester exit. The Nym SDK schedules fixed-size Sphinx data packets and sends cover traffic while idle. |
| Fast | Two WireGuard gateways. The `nym-smoldvpn` userspace stack handles TCP and DNS inside the tunnel. |

Switch modes in the toolbar or at `about:preferences#nym`. Open the route
icon to the left of the address bar to see the connected gateways.
By default, the three mix nodes vary by packet, so the panel groups them
instead of showing a fixed list of locations.
Randomized timing and padding do not make the connection a constant-rate
stream or make every packet on the wire the same size.

All tabs and windows share one route. Switching does not clear cookies,
site data or logins. Use HTTPS: exit operators can read unencrypted traffic.

### Change your exit

Open the route panel and select **New exit** to reconnect all tabs through
a different exit in the current mode. This keeps your country settings
and skips gateways that advertise the same IP as your previous exit.
It can change your public IP, but different exits may share an egress IP.
The button is disabled if no alternative is known, including when an exit
identity is pinned. Traffic stays blocked if the new connection fails.

<details>
<summary>Watch the route panel open and change exits</summary>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/new-exit.png">
  <img src="docs/media/new-exit.gif" alt="The panel traces a Mixnet route. New exit pauses browsing and redraws the last hop when the new route is ready." width="550" loading="lazy">
</picture>

</details>

### Choose a country

After login, click **Entry** or **Exit** in the route panel. Search by
country name or two-letter code, or choose **Automatic** to remove that
country restriction. Changing a country reconnects all tabs. Mixnet and
Fast remember separate choices.

Right-click either gateway in a connected route to copy its identity key.

<p>
  <img src="docs/media/route.png" alt="Route panel beside the address bar showing a simulated five-hop Mixnet route" width="49%" align="top">
  <img src="docs/media/countries.png" alt="Entry country picker with the Netherlands selected, Automatic and a searchable list of eligible countries" width="49%" align="top">
</p>

The list uses NymVPN's gateway directory and filters out incompatible
pairs. You can use the same country twice when two distinct gateways
qualify. If a saved choice becomes unavailable, browsing stays blocked
until you change it or a matching route becomes available.

## Advanced Mixnet settings

Open **Settings → Nym → Mixnet settings → Advanced** to choose entry and
exit countries or pin gateway identities. A pinned gateway must satisfy the
country, role and health checks. If no pair matches, browsing stays blocked.

You can also tune packet sizes, timing, cover traffic, route selection,
directory refreshes, delivery retries and anonymous reply blocks. The
[option list](proxy/options.json) defines the defaults and limits shared
by the dialog and the Rust helper. Changes are saved in the Firefox profile
and reconnect an active Mixnet session. Fast is unaffected.

![Advanced Mixnet settings showing packet timing, loop cover and packet sizes](docs/media/advanced.png)

Nonstandard timing and padding can make traffic easier to distinguish.
Disabling mix nodes sends data between gateways without mixing. Turning
off anonymous replies reveals your Mixnet address to the exit. To undo a
change, use **Modified only** and reset that field, or select **Restore
defaults** and save. The subscription check, TLS entry, private listener
and block on direct browsing cannot be disabled here.

## Network and storage

Firefox starts with a locked, unusable proxy. The browser enables a private
Unix socket (Linux and macOS) or a local, user-only named pipe (Windows)
only after the helper checks the subscription, confirms the server process
and completes a TLS request to `nym.com`. A failed switch or helper exit
leaves browsing blocked. Direct proxy fallback, browser DNS, WebRTC and
HTTP/3 are disabled.

Mixnet sends destination names to the Network Requester. Fast sends DNS
through the WireGuard tunnel to the SDK's resolver (currently Cloudflare).
The helper contacts Nym's account, credential, directory and gateway services
outside the browser proxy. This includes subscription rechecks and DNS for
those services. Nym and your network operator can observe connections to
those services. Extensions with proxy permissions can override browser
routing, so install only extensions you trust. The browser
does not protect external applications, downloaded files opened elsewhere
or a compromised local account.

Profile and device data locations:

* Linux: `$XDG_DATA_HOME/nym-browser` (default `~/.local/share/nym-browser`)
* Windows: `%LOCALAPPDATA%\NymBrowser`
* macOS: `~/Library/Application Support/NymBrowser`

Treat `accounts/` as sensitive: it contains device keys and bandwidth
credentials, not the access code. These remain after logout.

The optional `profile/nym-login.age` file contains the access code
encrypted by [age](https://github.com/str4d/rage) using scrypt
(N = 2¹⁷, r = 8, p = 1) and ChaCha20-Poly1305. Nym Browser doesn’t save
the unlock password, use an OS keychain for this login, or upload the
file. Anyone with a copy can try password guesses offline. Protect your
profile and backups: deletion doesn’t erase backups or guarantee secure
erasure. Encryption at rest doesn’t protect an unlocked session.

## Maintenance

This repository overlays the published Mullvad Browser bundle; it does not
rebuild Firefox. Tor Browser and Mullvad Browser share a common base.
`uv run build.py sources` checks out the corresponding source tags for
comparison using the commits in [upstream.json](upstream.json).

* [Upstream checks](docs/upstream.md) verify the signed stable browser and
  propose pin changes for review. Nym SDK versions are locked separately in
  [proxy/Cargo.lock](proxy/Cargo.lock). The [build adapters](proxy/prepare.py)
  align the NymVPN account crates with the SDK and replace the SDK's local TCP
  listener with a private socket or pipe. They also disable smoltcp's
  unused TUN and raw-socket backends and keep SQLx from treating a
  Windows drive letter as a port when checking SQLite queries.
* [Build and release Nym Browser](.github/workflows/release.yml) runs manually
  from Actions. It produces an unsigned build by default. See the
  [release setup](docs/updates.md#github-actions) before enabling publication.
* [Signed releases](docs/updates.md) check for updates through a verified Nym
  route. Click **Download** in the browser notification, then **Restart to
  install** on Windows or macOS, or quit and reopen via the launcher on Linux.
  Dismiss the notification to keep browsing. **Windows and macOS v5 and
  earlier need one manual upgrade** to a release with the new updater. Keep
  the entire extracted folder together, including the files beside the Mac app.
  Local builds are unsigned: update the checkout and rebuild instead.

The [native test workflow](.github/workflows/verify.yml) checks the packaged
launcher, login page, proxy and both authentication gates on every target.
Run the following on Linux after building:

```sh
cargo test --locked --release --manifest-path proxy/Cargo.toml --target-dir .cache/target
python3 -m unittest discover -s tests -v
node --experimental-vm-modules --test tests/*.test.mjs
```

Set `NYM_TEST_LIVE=1` for the Python suite only if you intend to register
a device and use subscription bandwidth. The live tests prompt for a code
and fetch `example.com` through each mode.

## License

Project code is licensed under [GPL-3.0-only](LICENSE). Upstream components
retain their own licenses; see `about:license` and the bundled browser docs.
Redistributors must provide applicable source and notices and check trademark
permissions.

The [NymVPN desktop app](https://github.com/nymtech/nym-vpn-client/tree/ce8101156ae5960a2961c5f11c77b06b0a10c8ea/nym-vpn-app)
provides the icons, country flags and palette. The [wordmark](https://github.com/nymtech/nym-vpn-client/blob/99609fe3ed312c551652be309fa6a5d39eb4e7dc/nym-vpn-app/src/assets/icons/nymvpn-text-logo.svg)
belongs to Nym. Space Grotesk is distributed under the
[SIL Open Font License](browser/art/OFL.txt).
