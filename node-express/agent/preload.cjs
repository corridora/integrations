'use strict';

// Installed outside the application; NODE_OPTIONS loads this before Express.
const { NodeSDK } = require('@opentelemetry/sdk-node');
const { HttpInstrumentation } = require('@opentelemetry/instrumentation-http');
const { ExpressInstrumentation } = require('@opentelemetry/instrumentation-express');
const { PinoInstrumentation } = require('@opentelemetry/instrumentation-pino');
const { WinstonInstrumentation } = require('@opentelemetry/instrumentation-winston');
const { OTLPTraceExporter } = require('@opentelemetry/exporter-trace-otlp-http');
const { OTLPLogExporter } = require('@opentelemetry/exporter-logs-otlp-http');
const { OTLPMetricExporter } = require('@opentelemetry/exporter-metrics-otlp-http');
const { BatchLogRecordProcessor } = require('@opentelemetry/sdk-logs');
const { PeriodicExportingMetricReader } = require('@opentelemetry/sdk-metrics');

const key = Symbol.for('corridora.collection.sdk');
if (!globalThis[key]) {
  const sdk = new NodeSDK({
    traceExporter: new OTLPTraceExporter(),
    logRecordProcessors: [new BatchLogRecordProcessor({ exporter: new OTLPLogExporter() })],
    metricReaders: [new PeriodicExportingMetricReader({ exporter: new OTLPMetricExporter(),
      exportIntervalMillis: Number(process.env.OTEL_METRIC_EXPORT_INTERVAL || 10000) })],
    instrumentations: [new HttpInstrumentation(), new ExpressInstrumentation(),
      new PinoInstrumentation(), new WinstonInstrumentation()],
  });
  sdk.start();
  globalThis[key] = sdk;
  // Preserve application signal handlers. Abrupt process termination can still
  // lose an in-flight batch; normal event-loop shutdown drains the providers.
  process.once('beforeExit', () => sdk.shutdown().catch(() => {
    console.error('Corridora: final telemetry export failed.');
  }));
}
