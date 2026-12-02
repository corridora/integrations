#!/usr/bin/env bash
set -euo pipefail

mode=setup
case "${1:-}" in
  '') ;;
  --start) mode=start ;;
  --verify) mode=verify ;;
  --help|-h)
    printf '%s\n' 'Usage: bash setup.sh [--start|--verify]' \
      'Install the pinned dependencies and create .env if missing.' \
      '--start runs the instrumented sample using .env.' \
      '--verify checks traces, logs and metrics against a local capture server.'
    exit 0 ;;
  *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
esac
if (( $# > 1 )); then printf '%s\n' 'Choose one option only.' >&2; exit 2; fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir"
command -v node >/dev/null
command -v npm >/dev/null
if [[ "$(node -p 'Number(process.versions.node.split(".")[0]) >= 24')" != true ]]; then
  printf '%s\n' 'Node.js 24 or later is required.' >&2
  exit 1
fi
if [[ ! -e .env && ! -L .env ]]; then
  (umask 077; set -o noclobber; cat env.example > .env)
fi
npm ci --ignore-scripts --no-audit --no-fund
case "$mode" in
  verify) exec node verify.cjs ;;
  start) exec node --env-file=.env --require ./instrumentation.cjs app.cjs ;;
  setup) printf '%s\n' 'Monitoring dependencies and .env are ready.' \
    'Review .env and start your Collector, then run: bash setup.sh --start' \
    'For an isolated local acceptance check: bash setup.sh --verify' ;;
esac
