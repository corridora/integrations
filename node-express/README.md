---
title: Instrument an Express application with OpenTelemetry
description: A tested CommonJS Express recipe for automatic request traces, correlated structured logs, and request metrics, with a local OTLP acceptance check.
order: 20
---

# Node.js + Express

This recipe connects a real Express workload to OpenTelemetry traces, logs, and metrics. Its verification runs entirely on loopback with synthetic credentials. Passing the local test proves instrumentation and export; it does not prove storage in Corridora.

Start with the [AI onboarding workflow](https://www.corridora.com/docs/ai/instrumentation), [common connection settings](https://www.corridora.com/docs/collect/setup/common), and [ingest reference](https://www.corridora.com/docs/reference/ingest). The existing [Node.js language guide](https://www.corridora.com/docs/collect/setup/backend/languages/javascript-typescript) remains the broader SDK reference.

## Set up monitoring

The canonical source is [corridora/integrations/node-express](https://github.com/corridora/integrations/tree/main/node-express). Clone the repository, or download the files listed below into one directory:

```sh
git clone https://github.com/corridora/integrations.git
cd integrations/node-express
bash setup.sh
bash setup.sh --verify
```

Download [setup.sh](https://www.corridora.com/docs-files/public/integrations/node-express/setup.sh) and [env.example](https://www.corridora.com/docs-files/public/integrations/node-express/env.example) when using individual files. The Bash script prepares monitoring dependencies and creates `.env` only if it is missing. It preserves existing configuration and does not execute `.env` as shell code. Use `bash setup.sh --help` for its options.

To run the instrumented sample, review `.env`, start a Collector at its configured endpoint (or configure direct Corridora export), then run `bash setup.sh --start`. Existing process environment variables take precedence over `.env`. The local `--verify` check uses its own isolated capture receiver instead of that destination. The script sets up the included sample; adapt an existing application using the guide below.

## Tested scope and versions

| Component | Exact tested version or scope |
| --- | --- |
| Runtime | Node.js **26.12.1**; the recipe declares Node.js 24 or later |
| Framework | Express **5.2.1**, CommonJS |
| OTel API | `@opentelemetry/api` **1.9.0** |
| OTel stable SDK family | Resources and metrics SDK **2.11.0** |
| OTel experimental SDK/exporter family | Node SDK, logs SDK/API, HTTP instrumentation, and all three HTTP/JSON exporters **0.222.0** |
| Express instrumentation | **0.70.0** |
| Transport | OTLP over HTTP **JSON** |
| Verification date | December 2, 2026 |

All direct dependencies are exact pins; the included lockfile also fixes transitive resolution. The successful run used Node.js 26.12.1, not every runtime admitted by the engine constraint. Re-run the test on the application's actual runtime.

The included coverage is:

- **Traces:** automatic HTTP server and Express route spans, including an incoming W3C `traceparent`.
- **Logs:** a structured application logger bridge that emits a message, severity, attributes, and active trace/span context. It does not automatically forward `console.log()`, Pino, or Winston.
- **Metrics:** the `corridora.example.requests` counter, labeled by route template, HTTP method, and response status. Request IDs, users, and raw URLs are not metric dimensions.

The source language guide records JavaScript logs as **Development**. Pin and test the logs components together. Express middleware/handler spans can represent only their synchronous portion; use the HTTP server span for overall response timing.

## Get the complete recipe

Download these files into one new directory:

- [package.json](https://www.corridora.com/docs-files/public/integrations/node-express/package.json)
- [package-lock.json](https://www.corridora.com/docs-files/public/integrations/node-express/package-lock.json)
- [instrumentation.cjs](https://www.corridora.com/docs-files/public/integrations/node-express/instrumentation.cjs)
- [app.cjs](https://www.corridora.com/docs-files/public/integrations/node-express/app.cjs)
- [logger.cjs](https://www.corridora.com/docs-files/public/integrations/node-express/logger.cjs)
- [verify.cjs](https://www.corridora.com/docs-files/public/integrations/node-express/verify.cjs)
- [recipe.json](https://www.corridora.com/docs-files/public/integrations/node-express/recipe.json)
- [setup.sh](https://www.corridora.com/docs-files/public/integrations/node-express/setup.sh)
- [env.example](https://www.corridora.com/docs-files/public/integrations/node-express/env.example)

The recipe metadata describes its coverage, versions, artifacts, and acceptance checks. These files are a standalone reference application; adapting an existing repository requires the inspection steps below.

## Run the local acceptance check

From the downloaded directory:

```sh
npm ci --ignore-scripts
npm test
```

The verifier starts an OTLP receiver on `127.0.0.1` and the instrumented Express application in a child process. It supplies an isolated environment containing only test configuration, so inherited exporter endpoints, credentials, proxies, and `NODE_OPTIONS` cannot redirect test telemetry.

It then:

1. Sends a successful `/work` request and a controlled `/fail` request with fresh trace context.
2. Checks HTTP 200 and 503 responses and the trace IDs observed by the application.
3. Sends SIGTERM and waits for the application to stop accepting work and flush all three providers.
4. Decodes captured OTLP JSON and checks server spans, parent IDs, durations, response status, correlated log records, counter points, resource identity, and the configured test header.
5. Exits nonzero when a required request, signal, correlation field, or graceful shutdown result is missing.

The test deliberately sets long batch/metric intervals, so its assertions depend on the shutdown drain. A JSON acceptance record on stdout reports `status: "passed"`, the runtime, counts, and example trace IDs. `storedInCorridora` remains `false`.

The checked run produced four spans and two application logs for two requests. Additional metric records can come from SDK or HTTP instrumentation; the acceptance check specifically requires the named request counter for both routes.

## Connect to a local Collector or Corridora

For a local Collector that accepts unauthenticated OTLP/HTTP on loopback, start from a fresh standalone recipe shell. Inspect any existing `OTEL_*` variables first: inherited signal-specific endpoints and headers can override this example's shared settings.

```sh
bash setup.sh
node --env-file=.env --require ./instrumentation.cjs app.cjs
```

Keep `.env` out of version control. The included file contains no credentials. From a second terminal, generate a request:

```sh
curl --fail http://127.0.0.1:3000/work
```

For direct Corridora export, supply the deployment's HTTPS ingest base URL as `OTEL_EXPORTER_OTLP_ENDPOINT`. Supply `OTEL_EXPORTER_OTLP_HEADERS` through the application's server-side secret mechanism with `X-CORRIDORA-KEY` and the ingest key. Preserve the opaque key, encoding the header value as required by the OTLP environment-header format. Do not paste credentials into an agent conversation or commit them with the recipe.

These exporter packages select HTTP/JSON. Set `OTEL_EXPORTER_OTLP_PROTOCOL=http/json`; changing that variable to `http/protobuf` does not turn a JSON exporter into a protobuf exporter. Existing applications already using protobuf can retain their compatible protobuf exporters.

The shared endpoint is a **base URL**. Exporters append `/v1/traces`, `/v1/logs`, and `/v1/metrics`. An explicitly configured signal endpoint overrides the shared endpoint and must contain its complete matching signal path. Per-signal headers can likewise override shared headers. Inspect those settings before adapting an existing application; do not clear working settings blindly.

Choose a stable `OTEL_SERVICE_NAME`. Set release and environment through `OTEL_RESOURCE_ATTRIBUTES`, using `service.version` and `deployment.environment.name`. One organization can receive several services; changing an ingest key label does not establish service identity.

After sending to Corridora, follow [the stored-data verification guide](https://www.corridora.com/docs/collect/setup/verification). Inspect the actual trace, log correlation fields, metric series, service, and time window. An exporter response or the recipe's local pass is not a substitute for that check.

## Adapt an existing project without a second SDK

Before copying code, inspect the dependency manifest, lockfile, startup scripts, existing instrumentation imports/preloads, logger, and shutdown lifecycle.

1. **If an OTel SDK already exists, extend it.** Add the required exporter, reader, processor, or instrumentation to that provider. Reuse its resource and context setup. Do not instantiate the recipe's `NodeSDK` alongside it.
2. **Initialize before imports.** The tested command preloads `instrumentation.cjs` before HTTP and Express load. Move the setup to the application's existing bootstrap boundary.
3. **Bridge the actual logger.** The included `logger.cjs` is an explicit adapter to the OTel Logs API. For another logging library, use its supported bridge or instrumentation and verify emitted OTLP records contain real trace/span fields.
4. **Add bounded measurements.** Place counters around real operations and use route templates or other finite dimensions. Do not introduce request-specific metric labels.
5. **Merge shutdown ownership.** Stop new work, drain in-flight work, flush final metrics, and shut down the SDK once. The sample has a ten-second deadline and reports a failure if that deadline is exceeded.
6. **Retest the real request path.** Verify at least one success and failure, then propagation through relevant downstream boundaries. Remove the sample `/fail` route when adapting the application.

The bootstrap's guard prevents reinitializing this recipe's own instance. It does not detect every provider that another library might have installed.

## Module and runtime limits

This recipe tests **CommonJS**. Renaming the files to `.mjs`, replacing `require` with static imports, or applying this preload to an ESM application is not an equivalent tested setup. For ESM or compiled TypeScript, follow the relevant instrumentation loading support and confirm that framework/client modules are instrumented before use.

The sample does not install database, queue, outbound `fetch`/Undici, browser, or framework-specific serverless instrumentation. It also does not configure production sampling, retention, redaction, Collector persistence, or receiver authentication. Those settings depend on the application and deployment; use the linked source guides and repeat acceptance checks after changing them.

Primary references: [OpenTelemetry Node SDK configuration](https://open-telemetry.github.io/opentelemetry-js/modules/_opentelemetry_sdk-node.html), [OTLP/HTTP JSON logs exporter](https://open-telemetry.github.io/opentelemetry-js/modules/_opentelemetry_exporter-logs-otlp-http.html), and [OpenTelemetry's Node.js introduction](https://opentelemetry.io/docs/languages/js/getting-started/nodejs/).
