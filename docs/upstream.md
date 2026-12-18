# Checking the browser engine

Run `python3 tools/upstream.py --dry-run` with Python 3.12+, Git, curl and
GnuPG. Use `--write` to update `browser` and all four engine pins in
`upstream.json` for a newer stable version. A downgrade, changed pins for the
same version or failed verification stops the check.

The checker verifies detached signatures for the Linux x86-64 and ARM64
tarballs, Windows x64 installer, universal macOS disk image and checksum
list. Each archive must also match the signed SHA-256 list. The temporary
keyring requires both fingerprints in
[Mullvad’s verification guide](https://mullvad.net/en/help/verifying-mullvad-browser-signature).
On key rotation, verify the new fingerprints independently before changing
the constants. The checker examines both Linux archives, and each native
build checks its own `version.json` against the release, architecture
and channel. The checker uses the highest annotated `mb-<version>-buildN`
tag (`browser.build` defaults to 1), reads `projects/firefox/config` at its
peeled commit, and resolves the sibling Tor and Mullvad tags. The signed
`application.ini` must match the Mullvad commit. Tag resolution trusts Tor’s
GitLab over HTTPS; it does not verify tag signatures or reproduce the build.

**Check Mullvad Browser** runs daily on the default branch. A manual run
defaults to a dry run. Both build and test proposed changes on a read-only
runner. Only a successful, non-dry update can write to GitHub: it creates or
refreshes one PR on `automation/mullvad-browser`. Reserve that branch for the
workflow. Review the source changes and test routing before merging; the
workflow never merges or publishes a release.

Enable **Settings → Actions → General → Workflow permissions → Allow GitHub
Actions to create and approve pull requests** if PR creation is blocked.
The workflow does not approve PRs. Check the linked run for test results;
the default `GITHUB_TOKEN` may not trigger a separate PR workflow.
