# Corridora server collection integrations

These integrations install OpenTelemetry **collection on an existing server** and forward it to **Corridora**. Each folder contains `setup.sh`, `env.example`, the instrumentation agent, and a README mirrored exactly to the published guide.

- [Node.js + Express](node-express/README.md): an existing CommonJS Express systemd service; request traces, HTTP metrics, and supported Pino/Winston logs.
- [Python + FastAPI](python-fastapi/README.md): an existing Uvicorn service and virtualenv; request traces, metrics, and standard-library log integration.
- [WordPress + Apache](wordpress-php-apache/README.md): an existing WordPress site; mod_php or a named FPM pool, request and database traces.

## Install collection

On the existing Linux server, clone this repository, copy the selected `env.example` to a private server configuration, and edit its service/runtime paths. Load `CORRIDORA_INGEST_KEY` through your secret mechanism. Then run the selected script as root:

```sh
sudo --preserve-env=CORRIDORA_INGEST_KEY bash node-express/setup.sh --config /path/to/private/server.env --dry-run
sudo --preserve-env=CORRIDORA_INGEST_KEY bash node-express/setup.sh --config /path/to/private/server.env
```

Application → loopback Collector → authenticated HTTPS Corridora is the installed pipeline. The Collector key stays out of application environments. Setup installs collection dependencies, writes scoped service/SAPI configuration, starts a dedicated Collector, and restarts only the named service(s). It does not provision a sample app or workload. See each guide for supported runtimes and signal coverage.

`--dry-run` inspects without applying changes. `--rollback` restores the saved startup configuration and disables this installation's Collector; packages, native extensions, and queued data remain. Config files are parsed as data, not sourced as shell scripts. Existing SDKs and startup hooks must be integrated explicitly rather than duplicated.

## Documentation mirrors

The example README files are the source for the public guides. Their contents and links are copied unchanged:

- `node-express/README.md` → `/docs/ai/node-express`
- `python-fastapi/README.md` → `/docs/ai/python-fastapi`
- `wordpress-php-apache/README.md` → `/docs/integrations/wordpress-php-apache`

```sh
python3 scripts/sync-docs.py --docs-root /path/to/corridora/docs
python3 scripts/sync-docs.py --docs-root /path/to/corridora/docs --check
```

The allowlist mirrors agent/setup sources and removes the retired sample-launch assets. Credentials and runtime directories are excluded. Commit changes separately in the integrations and docs repositories, then publish the docs through their normal release.

## Validate

```sh
docker build -f tests/server/Dockerfile -t corridora-server-collection-test .
docker run --rm corridora-server-collection-test
```

The unprivileged Linux fixture starts real existing apps, runs the installers, validates native configs and file permissions, sends real OTLP through the Collector to a TLS-authenticated Corridora-format receiver, and checks redaction, repeat installs, dry runs, and rollback. Service-control calls use a `systemctl` stand-in. Node/Python fixture processes run as container root to read their environment without adding container capabilities; production services need not run as root. This is not a production systemd or real Corridora-account test.

New integrations belong in their own top-level folder and must configure collection for the existing server, target Corridora, include a Bash entry point and configuration example, document exact effects and coverage, and register their public sources in `scripts/sync-docs.py`.
