# Corridora integration examples

Canonical source for the runnable examples in [Corridora's Integration Examples](https://www.corridora.com/docs/integrations). Each integration has its own folder, `README.md`, Bash monitoring setup script, and `env.example` when configuration is needed.

- [Node.js and Express](node-express/README.md): automatic request traces, correlated application logs, and request metrics over OTLP/HTTP JSON.
- [Python and FastAPI](python-fastapi/README.md): request traces, correlated logs, and metrics over OTLP/HTTP protobuf.
- [WordPress, PHP, and Apache](wordpress-php-apache/README.md): a disposable WordPress/MariaDB/Collector/Jaeger lab with automatic request and database traces.

Clone this repository and run the setup script from an example folder:

```sh
git clone https://github.com/corridora/integrations.git
cd integrations/node-express
bash setup.sh
bash setup.sh --verify
```

`bash setup.sh` installs or prepares that example's monitoring dependencies and creates `.env` only when it is missing. It preserves existing `.env` files. `--verify` runs local acceptance checks with synthetic traffic; `--start` starts the instrumented sample using its configuration. Use `bash setup.sh --help` for example-specific options. Scripts work when invoked from another working directory too.

For Node.js and FastAPI, start a Collector before `--start`, or configure direct HTTPS export to Corridora. WordPress `--start` starts its local Collector and Jaeger as part of Compose. WordPress also supports `--start --corridora` after its Corridora endpoint and key have been configured. `--verify` does not establish real Corridora ingestion.

These scripts set up the included examples. Adapting an existing application, PHP installation, or service remains a separate deployment step described in each guide. Runtime dependencies, credentials, virtual environments, and local telemetry stay out of Git.

## Documentation mirrors

Each example's `README.md` is the source for its published guide. Guide text and links are copied unchanged so the README and docs remain byte-for-byte identical. Links to related guides and public downloads use absolute Corridora URLs so they work in both GitHub and the docs site. The other files in each folder are mirrored as public docs downloads; runtime files such as `.env` are never copied.

The existing guide URLs are preserved:

- `node-express/README.md` → `/docs/ai/node-express`
- `python-fastapi/README.md` → `/docs/ai/python-fastapi`
- `wordpress-php-apache/README.md` → `/docs/integrations/wordpress-php-apache`

With the separate `corridora/docs` checkout available, sync or check the mirrors:

```sh
python3 scripts/sync-docs.py --docs-root /path/to/corridora/docs
python3 scripts/sync-docs.py --docs-root /path/to/corridora/docs --check
```

Commit changes separately in both repositories. Re-run the example's acceptance checks after changing its code, setup script, dependencies, or configuration. Then sync the docs and publish them through the normal docs release.

## Adding an example

Create a top-level folder containing `README.md`, `setup.sh`, the runnable integration, pinned dependency files, and `env.example` as needed. The setup script must preserve existing configuration, offer `--help`, and document what it starts. Include a meaningful local acceptance check and state its tested runtime, signal coverage, and remaining gaps. Register the guide path and explicit downloadable file list in `scripts/sync-docs.py`; do not copy whole runtime directories into public documentation.
