# Python + FastAPI

Add automatically generated request traces, structured application logs, and a request counter to a FastAPI service with an explicit OpenTelemetry SDK setup. This recipe uses OTLP/HTTP protobuf for all three signals and verifies actual exported records against a local capture server.

Download [app.py](https://www.corridora.com/docs-files/public/integrations/python-fastapi/app.py), [requirements.txt](https://www.corridora.com/docs-files/public/integrations/python-fastapi/requirements.txt), [verify.py](https://www.corridora.com/docs-files/public/integrations/python-fastapi/verify.py), and the [setup script](https://www.corridora.com/docs-files/public/integrations/python-fastapi/setup.sh) into one directory. Start from [the AI instrumentation guide](https://www.corridora.com/docs/ai/instrumentation) when adapting these files with an assistant.

## Set up monitoring

The canonical source is [corridora/integrations/python-fastapi](https://github.com/corridora/integrations/tree/main/python-fastapi). Clone the repository, or download the files listed below into one directory:

```sh
git clone https://github.com/corridora/integrations.git
cd integrations/python-fastapi
bash setup.sh
bash setup.sh --verify
```

Download [setup.sh](https://www.corridora.com/docs-files/public/integrations/python-fastapi/setup.sh) and [env.example](https://www.corridora.com/docs-files/public/integrations/python-fastapi/env.example) when using individual files. The Bash script prepares monitoring dependencies and creates `.env` only if it is missing. It preserves existing configuration and does not execute `.env` as shell code. Use `bash setup.sh --help` for its options.

To run the instrumented sample, review `.env`, start a Collector at its configured endpoint (or configure direct Corridora export), then run `bash setup.sh --start`. Existing process environment variables take precedence over `.env`. The local `--verify` check uses its own isolated capture receiver instead of that destination. The script sets up the included sample; adapt an existing application using the guide below.

The script creates `.venv` without replacing an existing environment. Set `PYTHON=python3.14` (or another supported executable) before setup when selecting among installed interpreters. The startup wrapper loads `.env` through pinned `python-dotenv` **1.2.4** before starting Uvicorn. Set `APP_HOST` and `APP_PORT` in `.env` to change its default loopback address and port 8000.

## Prove the recipe locally

```sh
bash setup.sh --verify
```

No account, Collector, or real ingest key is required. The verifier starts FastAPI under Uvicorn, sends a real `GET /work` request, and decodes the OTLP protobuf sent to loopback ports. It clears inherited OpenTelemetry settings in the child process and supplies a fake local header.

A pass requires a server span with the expected service name, route, method, HTTP status, and incoming W3C parent context; a structured log correlated to that exact span; and a nonzero `demo.requests` counter. The capture server also checks the ingest header and content type. Long periodic export intervals make the test depend on graceful shutdown to flush all three signals. Missing or incorrect telemetry returns a nonzero exit code. For a negative control, `.venv/bin/python verify.py --expect-service deliberately-wrong` must fail.

Verified on 2026-12-02 with Python 3.14.6 on macOS arm64, FastAPI 0.141.1, Uvicorn 0.54.0, OpenTelemetry SDK/HTTP exporters 1.45.0, FastAPI instrumentation 0.66b0, Starlette 1.7.0, and protobuf 7.36.2. The successful run decoded 1 span, 1 log, and 4 metrics. All resolved dependencies are pinned. The selected packages require Python 3.10+, but other interpreters and operating systems were not tested. Python traces and metrics are Stable; logs are Development and contrib instrumentation has beta versions.

## Configure the destination and identity

For a standalone recipe on the same host as an OTLP/HTTP Collector, use a clean shell with no existing OTLP configuration:

```sh
export OTEL_SERVICE_NAME='checkout-api'
export OTEL_RESOURCE_ATTRIBUTES='service.namespace=commerce,service.version=1.0.0,deployment.environment.name=development'
export OTEL_EXPORTER_OTLP_ENDPOINT='http://127.0.0.1:4318'
export OTEL_EXPORTER_OTLP_PROTOCOL='http/protobuf'
export OTEL_EXPORTER_OTLP_TIMEOUT='5'
export OTEL_METRIC_EXPORT_INTERVAL='10000'
.venv/bin/python -m uvicorn app:create_app --factory --host 127.0.0.1 --port 8000
```

For an existing service, inspect its shared and signal-specific endpoint/header settings without printing secret values. Preserve working configuration and deliberately adjust only stale or conflicting variables for the intended destination. Do not clear overrides indiscriminately or change another project's configuration.

Configure the Collector using the [Collector guide](https://www.corridora.com/docs/collect/collector). For direct export, replace the shared endpoint with the HTTPS ingest base supplied by your Corridora deployment and add the header through your secret manager. For an interactive local session:

```sh
export OTEL_EXPORTER_OTLP_ENDPOINT='https://YOUR_INGEST_HOST'
export OTEL_EXPORTER_OTLP_HEADERS="$(.venv/bin/python -c 'import getpass; from urllib.parse import quote; print("X-CORRIDORA-KEY=" + quote(getpass.getpass("Ingest key: "), safe=""))')"
```

Restart the application after configuration changes. The SDK adds `/v1/traces`, `/v1/logs`, and `/v1/metrics` to the shared base URL. Signal-specific environment settings override the shared settings; inspect and adjust only stale or conflicting overrides. This recipe explicitly uses HTTP exporters, not gRPC. Read [connection and identity settings](https://www.corridora.com/docs/collect/setup/common) and the [ingest reference](https://www.corridora.com/docs/reference/ingest) for deployment-specific details. Keep credentials out of code, prompts, logs, and browser bundles.

Run `curl http://127.0.0.1:8000/work` from another terminal. Use the returned trace ID to inspect the request in Corridora and verify the associated log and service metric. The local test proves SDK export behavior; it does not prove a real ingest key, remote storage, or UI visibility. Finish with [the verification checklist](https://www.corridora.com/docs/collect/setup/verification).

## Adapt safely to an existing service

The app factory constructs one provider for each signal inside the serving worker. FastAPI instrumentation receives those providers explicitly before middleware is built. The application logger's `LoggingHandler` bridges structured `extra` fields into OTLP logs and captures the current request span; printing trace IDs alone does not export a log. The counter uses the route template and method as bounded attributes.

If an SDK is already configured, reuse its providers and existing lifecycle. Do not initialize a second set, run this example through `opentelemetry-instrument`, or apply both global FastAPI instrumentation and `instrument_app`. Initialize after worker creation: the shown Uvicorn factory command does this; preloading initialized providers in a pre-fork master is unsupported by this recipe.

Merge the telemetry shutdown into your existing lifespan handler. Drain requests and await background work first, then shut down all providers once. This example runs blocking shutdown outside the event loop. Allow sufficient process termination time; forced kills can lose buffered telemetry.

The request counter and structured log only describe successful `/work` executions. The example excludes `/health`, disables HTTP header capture, and does not log bodies. It does not instrument database clients, outbound HTTP, jobs, or browser sessions. It does not bridge every existing logger automatically. Multi-worker load, production TLS/authentication, Collector routing, and Corridora UI delivery need environment-specific checks.

## Give an assistant a concrete task

```text
Apply the Python FastAPI recipe to this service. First inspect its existing
OpenTelemetry setup, app creation, logging and worker lifecycle. Reuse any
existing providers. Add request instrumentation once, bridge the application
logger to OTLP, and add one bounded request counter if it is not duplicated.
Use environment-supplied endpoint and headers; never ask me to paste a key.
Preserve existing routes and lifespan work. Run a local protobuf capture test
that verifies the actual request span, correlated log, metric and shutdown.
Report the files changed, exact versions tested, commands and remaining gaps.
Do not deploy or claim remote ingestion is verified without evidence.
```

See the [Python language guide](https://www.corridora.com/docs/collect/setup/backend/languages/python), [upstream FastAPI instrumentation](https://opentelemetry-python-contrib.readthedocs.io/en/latest/instrumentation/fastapi/fastapi.html), and [upstream logging SDK](https://opentelemetry-python.readthedocs.io/en/latest/sdk/_logs.html) for the underlying APIs.
