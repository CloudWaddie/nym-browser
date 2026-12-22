# Checking the browser engine

Run `python3 tools/upstream.py --dry-run` with Python 3.12+, Git, curl and
GnuPG. Use `--write` to update `browser` and all four engine pins in
`upstream.json` for a newer stable version. A downgrade, changed pins for the
same version or failed verification stops the check.

The only release source is [Mullvad’s latest published stable release](https://github.com/mullvad/mullvad-browser/releases/latest).
The checker rejects drafts, prereleases and non-stable version tags, constructs
the download URLs itself, and requires exactly one copy of each expected
asset and signature. It verifies detached signatures for the Linux x86-64 and ARM64
tarballs, Windows x64 installer, universal macOS disk image and checksum
list. Each archive must also match a unique entry in the signed SHA-256 list. The temporary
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

## GitHub Actions

[Check Mullvad Browser](../.github/workflows/upstream.yml) is scheduled at
**04:23 UTC daily** on the default branch. GitHub can delay or drop scheduled
runs. To check immediately, select **Actions → Check Mullvad Browser → Run
workflow** on `main`. Leave **dry_run** checked to verify and test without
writing to GitHub. Uncheck it to allow PR creation.

1. Even with no update the workflow verifies the live release against the pins.
   If unchanged, it skips builds and writes. A failed check or incomplete
   upstream rollout creates no PR. Inspect the failed step and run a fresh
   check after the problem clears, or wait for the next schedule.
2. For new pins, the [native workflow](../.github/workflows/verify.yml) builds
   and tests the candidate on Linux x86-64 and ARM64, Windows x64, and Intel
   and Apple Silicon Macs. These read-only jobs don't save caches or upload
   candidate bundles. All five must succeed before a PR can be opened.
3. Only the final non-dry job gets `contents: write` and `pull-requests: write`.
   It uses the default-branch checkout, not build artifacts or PR code. It
   checks that the tested base is still current and creates a one-file PR
   on `automation/mullvad-browser-<version>`. It never pushes to an existing
   branch, edits a PR, approves, merges, signs or publishes a release.

Reserve those versioned branches for automation. An existing open or closed
PR on that branch suppresses repeat builds and proposals for that version
(dry runs still test). Reopen a deliberately closed PR by hand if needed.
A later stable version gets its own PR; close superseded proposals manually.
If the branch was created but PR creation failed, a fresh run can reuse it
only when its tree is exactly the candidate change on the tested base or an
ancestor with identical starting pins. Inspect conflicts manually.

**Repository settings:** allow Actions to run and, under **Settings → Actions
→ General → Workflow permissions**, enable **Allow GitHub Actions to create
and approve pull requests**. Branch rules must permit creating the automation
branch. No PAT or signing secret is needed. The PR links the successful
preflight run; these jobs do not count as checks on the PR head. GitHub
[requires approval for PR workflows triggered by `GITHUB_TOKEN`](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs).
Review the proposed diff and select **Approve workflows to run** when prompted
to run PR checks, including any required by branch protection.

Review the source changes and test routing before merging. Signing and
publishing still require the [separate manual release workflow](updates.md#github-actions).
