#!/usr/bin/env bash
# Install the built wheel into a fresh environment, away from the source tree.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
wheels=("$root"/dist/*.whl)
[ "${#wheels[@]}" -eq 1 ] || { echo "expected exactly one wheel in dist/" >&2; exit 1; }
uv venv -q "$tmp/venv"
py="$tmp/venv/bin/python"
[ -x "$py" ] || py="$tmp/venv/Scripts/python.exe"
uv pip install -q --python "$py" "${wheels[0]}"
cd "$tmp"
"$py" -I -c "import selector_health; print('wheel import ok')"
