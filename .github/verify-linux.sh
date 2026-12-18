#!/usr/bin/env bash
set -euo pipefail

rustup update stable
rustup default stable
python3 -m venv .venv
.venv/bin/pip install uv
.venv/bin/uv run build.py
cargo test --locked --release --manifest-path proxy/Cargo.toml --target-dir .cache/target
python3 -m unittest discover -s tests -v
for file in browser/*.js browser/*.mjs; do node --check "$file"; done
node --experimental-vm-modules --test tests/switch.test.mjs
sh -n nym-browser
