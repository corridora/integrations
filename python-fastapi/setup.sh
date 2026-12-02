#!/usr/bin/env bash
set -euo pipefail

mode=setup
case "${1:-}" in
  '') ;;
  --start) mode=start ;;
  --verify) mode=verify ;;
  --help|-h)
    printf '%s\n' 'Usage: bash setup.sh [--start|--verify]' \
      'Create .venv, install pinned dependencies and create .env if missing.' \
      'Set PYTHON to choose a Python 3.10+ executable.' \
      '--start runs the instrumented sample using .env.' \
      '--verify checks traces, logs and metrics against a local capture server.'
    exit 0 ;;
  *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
esac
if (( $# > 1 )); then printf '%s\n' 'Choose one option only.' >&2; exit 2; fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir"
python="${PYTHON:-python3}"
command -v "$python" >/dev/null
"$python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10 or later is required.")'
if [[ ! -e .venv && ! -L .venv ]]; then "$python" -m venv .venv; fi
if [[ ! -x .venv/bin/python ]]; then
  printf '%s\n' 'Existing .venv has no executable bin/python; it was left unchanged.' >&2
  exit 1
fi
if [[ ! -e .env && ! -L .env ]]; then
  (umask 077; set -o noclobber; cat env.example > .env)
fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
case "$mode" in
  verify) exec .venv/bin/python verify.py ;;
  start)
    exec .venv/bin/python - <<'PY'
import os
from dotenv import load_dotenv
import uvicorn

load_dotenv('.env', override=False)
port = int(os.environ.get('APP_PORT', '8000'))
if not 0 <= port <= 65535:
    raise ValueError('APP_PORT must be between 0 and 65535')
uvicorn.run('app:create_app', factory=True, host=os.environ.get('APP_HOST', '127.0.0.1'), port=port)
PY
    ;;
  setup) printf '%s\n' 'Monitoring dependencies and .env are ready.' \
    'Review .env and start your Collector, then run: bash setup.sh --start' \
    'For an isolated local acceptance check: bash setup.sh --verify' ;;
esac
