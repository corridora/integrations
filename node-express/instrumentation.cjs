'use strict';

// Preload before Express, HTTP, and application modules. This is a complete
// bootstrap for an app without an existing SDK, not a second provider to add.
const { NodeSDK } = require('@opentelemetry/sdk-node');
const { defaultResource, resourceFromAttributes, envDetector } = require('@opentelemetry/resources');
const { HttpInstrumentation } = require('@opentelemetry/instrumentation-http');
const { ExpressInstrumentation } = require('@opentelemetry/instrumentation-express');
const { OTLPTraceExporter } = require('@opentelemetry/exporter-trace-otlp-http');
const { OTLPLogExporter } = require('@opentelemetry/exporter-logs-otlp-http');
const { OTLPMetricExporter } = require('@opentelemetry/exporter-metrics-otlp-http');
const { BatchLogRecordProcessor } = require('@opentelemetry/sdk-logs');
const { PeriodicExportingMetricReader } = require('@opentelemetry/sdk-metrics');

const bootstrapKey = Symbol.for('corridora.node-express.recipe.telemetry');

function validateConfiguration() {
  if (!process.env.OTEL_SERVICE_NAME?.trim()) throw new Error('Set a stable OTEL_SERVICE_NAME before starting the application.');
  if (process.env.OTEL_SDK_DISABLED === 'true') throw new Error('This recipe requires its SDK to be enabled.');
  for (const signal of ['TRACES', 'LOGS', 'METRICS']) {
    const protocol = process.env['OTEL_EXPORTER_OTLP_' + signal + '_PROTOCOL'] || process.env.OTEL_EXPORTER_OTLP_PROTOCOL;
    if (protocol && protocol !== 'http/json') throw new Error('This recipe uses OTLP/HTTP JSON; set the exporter protocol to http/json.');
    const exporter = process.env['OTEL_' + signal + '_EXPORTER'];
    if (exporter && exporter !== 'otlp') throw new Error('This recipe configures all three OTLP exporters; resolve conflicting exporter settings before starting.');
    const specific = process.env['OTEL_EXPORTER_OTLP_' + signal + '_ENDPOINT'];
    const endpoint = specific || process.env.OTEL_EXPORTER_OTLP_ENDPOINT;
    if (!endpoint) throw new Error('Set OTEL_EXPORTER_OTLP_ENDPOINT or an explicit endpoint for each signal.');
    let url;
    try { url = new URL(endpoint); } catch { throw new Error('An OTLP endpoint is not a valid URL.'); }
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error('Use an HTTP(S) OTLP endpoint without embedded credentials, query parameters, or a fragment.');
    if (!specific && /\/v1\/(?:traces|logs|metrics)\/?$/.test(url.pathname)) throw new Error('The shared OTLP endpoint must be a base URL without a signal path.');
    if (specific && !url.pathname.endsWith('/v1/' + signal.toLowerCase())) throw new Error('Signal-specific OTLP endpoints must include their matching /v1/ path.');
  }
}

function initialize() {
  if (globalThis[bootstrapKey]) return globalThis[bootstrapKey];
  validateConfiguration();
  // The constructors intentionally read standard endpoint/header environment
  // variables. Per-signal overrides take precedence; no secret is copied into code.
  const metricReader = new PeriodicExportingMetricReader({
    exporter: new OTLPMetricExporter(),
  });
  const sdk = new NodeSDK({
    resource: defaultResource().merge(resourceFromAttributes({
      'service.name': process.env.OTEL_SERVICE_NAME,
    })),
    resourceDetectors: [envDetector],
    traceExporter: new OTLPTraceExporter(),
    logRecordProcessors: [new BatchLogRecordProcessor({ exporter: new OTLPLogExporter() })],
    metricReaders: [metricReader],
    instrumentations: [new HttpInstrumentation(), new ExpressInstrumentation()],
  });
  sdk.start();
  let shutdownPromise;
  const telemetry = {
    shutdown() {
      if (!shutdownPromise) shutdownPromise = (async () => {
        let failed = false;
        // Collect the final counter values even if the periodic interval has not
        // elapsed. The SDK then drains and shuts down all three providers.
        try { await metricReader.forceFlush(); } catch { failed = true; }
        try { await sdk.shutdown(); } catch { failed = true; }
        if (failed) throw new Error('Telemetry did not flush and shut down successfully.');
      })();
      return shutdownPromise;
    },
  };
  globalThis[bootstrapKey] = telemetry;
  return telemetry;
}

module.exports = initialize();
