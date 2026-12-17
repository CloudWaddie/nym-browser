# Nym Browser

An independent desktop browser based on the Tor Project and Mullvad's hardened
browser engine, with browser-only routing through Nym. Not an official Nym,
Mullvad or Tor Project release.

**Development build · Linux x86-64.** Mixnet works without installing a VPN
service. Fast is experimental: it needs a NymVPN account and a compatible
Linux kernel. It has not been verified end to end with a subscription. This is
not an audited anonymity tool.

## Build and run

Use a regular user account. You need [uv](https://docs.astral.sh/uv/),
Python 3.12+ at `/usr/bin/python3`, Cairo, and the libraries required by
[Mullvad Browser](https://mullvad.net/en/download/browser/linux).

```sh
uv run build.py
./dist/nym-browser/nym-browser
```

The build downloads pinned Linux releases, verifies their SHA-256 hashes and
the engine's source stamp, and assembles a portable directory. Copy the whole
directory to move it. Close the browser before rebuilding. The profile lives
in `$XDG_DATA_HOME/nym-browser` (default `~/.local/share/nym-browser`).

**Updates are manual.** Do not install a stock browser update over this
directory: it would remove the network controls. Pull reviewed upstream pin
changes and rerun the build. The bundled updater is removed.

## Using Nym

Choose **Log in with NymVPN** to connect in Fast mode. The browser asks for
your 24-word access code in a native prompt if the client has no saved
account. The home page never receives the code. **Continue as guest** starts
Mixnet without an account.

Click **Mixnet** or **Fast** in the toolbar to switch in one step. Switching
blocks traffic until the new route passes its check. Fast still requires a
login the first time. A failed switch leaves the browser offline; select
the other mode to reconnect. All tabs and windows share the same route.
Switching does not clear cookies or close tabs. Use session reset to separate
identities.

Click the route icon to the left of the site lock, or the Nym icon in the
toolbar, to inspect the current route or disconnect. The panel shows the
selected gateways, their directory locations when known, and the current
tab's destination. This is not a record of past requests. Mixnet's three
intermediate nodes vary by packet; they are not a fixed circuit.

- **Mixnet:** A fresh `nym-socks5-client` registers with a TLS gateway and
  uses a different exit's Network Requester. The client adds the three mix
  layers. Selection combines the Nym validator directory with NymVPN's public
  gateway probes. The standalone client needs no NymVPN subscription.
  Exit policies, bandwidth and latency vary. Setup tries up to three routes.
  Temporary client keys and databases are removed on orderly shutdown, not
  guaranteed after a crash. The underlying
  client listens on an ephemeral loopback port without authentication; other
  local processes could use it while running.
- **Fast (experimental):** Launches the pinned `nym-vpnd` and `nym-vpnc` in
  private Linux user, PID, mount and network namespaces. `slirp4netns`
  supplies the uplink. Namespace root maps to the invoking user, not host
  root. The host needs unprivileged user namespaces, user access to
  `/dev/net/tun`, nftables support, `unshare`, `mount`, libmnl, libnftnl
  and libdbus. No host daemon, host route edits or sudo. Unsupported systems
  stay offline; Fast does not silently substitute Mixnet.

  The native password prompt passes an API account recovery phrase to the
  isolated Nym client over stdin, not a web page or command-line argument.
  NymVPN stores account state in the profile's sibling `fast/` directory;
  treat it as sensitive. Removing that directory while the browser is closed
  discards local account data, not the remote device registration. Fast
  supports IPv4 TCP destinations. DNS goes to Cloudflare over HTTPS through
  the exit tunnel, not the host resolver.

The browser starts with a locked, unusable SOCKS target. Only a successful
TLS check to `nym.com` **through the route** enables a private Unix socket.
Disconnect or helper exit restores the blocked target and drops HTTP
connections. WebRTC, HTTP/3, browser DNS and direct proxy failover are disabled.
Nym's own directory, account and gateway bootstrap traffic must leave the
machine before a tunnel exists. Other apps, external handlers, installed
extensions and local malware are outside this protection. Use HTTPS: the
exit can read unencrypted traffic. The globe illustrates hop count, not the
actual path or a live map.

## Upstream sync

Tor Browser and Mullvad Browser are sibling builds on the shared Base Browser
patch set. Mullvad's tree already excludes Tor Connect, circuits, the Tor
daemon and onion services. Nym uses that release as the engine, not a Tor
bundle with its proxy turned off. We retain private browsing, fingerprinting
defenses, letterboxing, NoScript and uBlock Origin, but remove the Mullvad
extension and DoH defaults.

`build.py` applies a chrome/resource overlay, not a Firefox source rebuild or
a WebExtension. The upstream C++ `about:mullvad-browser` registration and
actor names remain internal integration points. `browser/` contains the UI,
window actors and parent-process controller. `network/` contains the route
workers. No Firefox source snapshots or release binaries are committed.

```sh
uv run build.py sources
```

This creates filtered, no-checkout clones of all three pinned tags under
`.cache/`. Use `git -C <clone> show HEAD:<path>` to inspect files, or set
up a sparse checkout. To update:

1. Check `projects/firefox/config` in the matching
   [tor-browser-build](https://gitlab.torproject.org/tpo/applications/tor-browser-build)
   `mb-<version>-build1` tag. Compare the corresponding
   [Tor](https://gitlab.torproject.org/tpo/applications/tor-browser) and
   [Mullvad](https://gitlab.torproject.org/tpo/applications/mullvad-browser)
   `browser/components`, `browser/app/profile`, branding and actor changes.
2. Verify release signatures independently, update the peeled commit IDs,
   URLs and hashes in `upstream.json`, then rerun `sources` and the build.
   Upstream changes to expected patch locations should fail the build. Review
   the result; a checksum alone doesn't establish trust in a new release.
3. Run the tests below. Check startup without a route, the toolbar across
   windows, cancellation, loss of the helper while browsing, and both modes
   on a compatible system. Check that Fast uses two TUNs, with `tun1` the
   exit, before updating the NymVPN pin.

```sh
python3 -m unittest discover -s tests -v
node --experimental-vm-modules --test tests/switch.test.mjs
# Optional: registers a temporary client and fetches example.com over Nym.
NYM_TEST_LIVE=1 python3 -m unittest discover -s tests -v
```

## Sources and licenses

The new code is GPL-3.0-only. Upstream browser code and resources retain their
original licenses (including MPL 2.0); see `about:license` and the bundled
`MullvadBrowser/Docs`. Before redistributing binaries, supply the corresponding
source and license notices for each component and review trademark permissions.

- [Nym client](https://github.com/nymtech/nym/tree/nym-binaries-v2026.24-kyoto),
  [NymVPN](https://github.com/nymtech/nym-vpn-client/tree/nym-vpn-v2026.18.0)
  and [slirp4netns](https://github.com/rootless-containers/slirp4netns/tree/v1.3.8).
- App icon, mode glyphs and dark palette: [NymVPN desktop](https://github.com/nymtech/nym-vpn-client/tree/ce8101156ae5960a2961c5f11c77b06b0a10c8ea/nym-vpn-app)
  (`public/icon.svg`, `src/assets/icons/gateway-mode/`, `src/styles.css`).
  The login wordmark comes from [NymVPN's desktop SVG](https://github.com/nymtech/nym-vpn-client/blob/99609fe3ed312c551652be309fa6a5d39eb4e7dc/nym-vpn-app/src/assets/icons/nymvpn-text-logo.svg).
  The Nym marks belong to their respective owners.
- [Space Grotesk](https://github.com/google/fonts/tree/main/ofl/spacegrotesk)
  (OFL, see `browser/art/OFL.txt`). Globe derived from public-domain
  [Natural Earth](https://www.naturalearthdata.com/) 1:110m land data.
