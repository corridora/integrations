#!/usr/bin/env bash
set -euo pipefail

mode=setup
corridora=false
for option in "$@"; do
  case "$option" in
    --start|--verify)
      if [[ "$mode" != setup ]]; then printf '%s\n' 'Choose --start or --verify.' >&2; exit 2; fi
      mode="${option#--}" ;;
    --corridora) corridora=true ;;
    --help|-h)
      printf '%s\n' 'Usage: bash setup.sh [--start [--corridora]|--verify]' \
        'Create .env if missing and validate the monitoring configuration.' \
        '--start builds the disposable WordPress/Collector/Jaeger lab.' \
        '--verify starts the local lab and runs the PHP trace verifier.' \
        '--corridora switches the Collector to the configured Corridora destination.'
      exit 0 ;;
    *) printf 'Unknown option: %s\n' "$option" >&2; exit 2 ;;
  esac
done
if [[ "$corridora" == true && "$mode" != start ]]; then
  printf '%s\n' '--corridora requires --start and cannot be combined with --verify.' >&2
  exit 2
fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir"
command -v docker >/dev/null
docker compose version >/dev/null
if [[ "$mode" == verify ]]; then command -v php >/dev/null; fi
if [[ ! -e .env && ! -L .env ]]; then
  (umask 077; set -o noclobber; cat env.example > .env)
fi
compose=(docker compose --project-directory "$script_dir" --env-file "$script_dir/.env" -f "$script_dir/compose.yaml")
if [[ "$corridora" == true ]]; then compose+=(-f "$script_dir/compose.corridora.yaml"); fi
"${compose[@]}" config --quiet
if [[ "$mode" == setup ]]; then
  printf '%s\n' 'Monitoring configuration and .env are ready.' \
    'Run bash setup.sh --start, or bash setup.sh --verify for local acceptance.'
  exit 0
fi
docker info >/dev/null
"${compose[@]}" up -d --build
ready=false
for ((attempt = 0; attempt < 30; attempt++)); do
  if "${compose[@]}" exec -T wordpress php -r \
    'if (!is_file("/var/www/html/wp-config.php")) exit(1); $s = @fsockopen("127.0.0.1", 80, $errno, $error, 1); if (!$s) exit(1); fclose($s);'; then
    ready=true
    break
  fi
  sleep 1
done
if [[ "$ready" != true ]]; then
  printf '%s\n' 'WordPress did not become ready; inspect docker compose logs wordpress.' >&2
  exit 1
fi
wordpress_address="$("${compose[@]}" port wordpress 80)"
"${compose[@]}" exec -T -e OTEL_SDK_DISABLED=true -e OTEL_PHP_DISABLED_INSTRUMENTATIONS=wordpress \
  -e WORDPRESS_SITE_URL="http://$wordpress_address" \
  wordpress php /opt/otel-wordpress/setup.php
if [[ "$mode" == verify ]]; then
  jaeger_address="$("${compose[@]}" port jaeger 16686)"
  service="$("${compose[@]}" exec -T wordpress php -r 'echo getenv("OTEL_SERVICE_NAME");')"
  exec php verify.php --wordpress-url="http://$wordpress_address" --jaeger-url="http://$jaeger_address" --expect-service="$service"
fi
printf '%s\n' 'The instrumented WordPress lab is running.' \
  'Inspect docker compose ps for local ports; no existing host installation was changed.'
