#!/usr/bin/env bash
set -euo pipefail

rustup update stable
rustup default stable
python -m venv .venv
if [[ -d .venv/Scripts ]]; then
  export PATH="$PWD/.venv/Scripts:$PATH"
else
  export PATH="$PWD/.venv/bin:$PATH"
fi
python -m pip install uv certifi pillow
uv run --python 3.12 build.py
cargo test --locked --release --manifest-path proxy/Cargo.toml --target-dir .cache/target
if [[ "$RUNNER_OS" == Linux ]]; then
  python -m unittest discover -s tests -v
else
  python -m unittest discover -s tests -p test_network.py -v
  python -m pip install --only-binary=:all: pynacl==1.6.2
  python -m desktop.verify_update
fi
for file in browser/*.js browser/*.mjs; do node --check "$file"; done
node --experimental-vm-modules --test tests/*.test.mjs
sh -n nym-browser
python -m desktop.verify
