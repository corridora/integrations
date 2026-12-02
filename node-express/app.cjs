'use strict';

// Requiring the preloaded module returns its existing instance. Keep this first
// if adapting the sample, before importing instrumented framework/client modules.
const telemetry = require('./instrumentation.cjs');
const express = require('express');
const { metrics, trace, SpanStatusCode } = require('@opentelemetry/api');
const logger = require('./logger.cjs');

const app = express();
const requests = metrics.getMeter('corridora.node-express.application', '1.0.0')
  .createCounter('corridora.example.requests', {
    description: 'Requests handled by the example routes.',
    unit: '{request}',
  });
app.disable('x-powered-by');

app.get('/work', async (_request, response) => {
  await new Promise((resolve) => setTimeout(resolve, 10));
  const attributes = { 'http.route': '/work', 'http.request.method': 'GET', 'http.response.status_code': 200 };
  requests.add(1, attributes);
  logger.info('request.completed', attributes);
  const traceId = trace.getActiveSpan()?.spanContext().traceId;
  response.json({ ok: true, traceId });
});

// A controlled failure for testing status, severity, and trace correlation.
// Remove this diagnostic route when adapting the recipe to a real application.
app.get('/fail', (_request, response) => {
  const attributes = { 'http.route': '/fail', 'http.request.method': 'GET', 'http.response.status_code': 503 };
  trace.getActiveSpan()?.setStatus({ code: SpanStatusCode.ERROR, message: 'Synthetic example failure' });
  requests.add(1, attributes);
  logger.error('request.failed', attributes);
  response.status(503).json({ ok: false, traceId: trace.getActiveSpan()?.spanContext().traceId });
});

const port = Number(process.env.PORT || 3000);
if (!Number.isInteger(port) || port < 0 || port > 65535) throw new Error('PORT must be an integer from 0 to 65535.');
const host = process.env.HOST || '127.0.0.1';
const server = app.listen(port, host, () => {
  const actualPort = server.address().port;
  console.log('Example listening on ' + host + ':' + actualPort);
  if (process.send) process.send({ type: 'ready', port: actualPort });
});

let stopping = false;
async function stop() {
  if (stopping) return;
  stopping = true;
  const deadline = setTimeout(() => {
    console.error('Graceful shutdown exceeded its 10 second deadline.');
    process.exit(1);
  }, 10000);
  try {
    // Stop new requests and drain existing work before flushing telemetry.
    await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
    await telemetry.shutdown();
    process.exitCode = 0;
  } catch {
    console.error('Application or telemetry shutdown failed.');
    process.exitCode = 1;
  } finally {
    clearTimeout(deadline);
    if (process.connected) process.disconnect();
  }
}
process.once('SIGTERM', stop);
process.once('SIGINT', stop);
server.once('error', async () => {
  console.error('The application could not start its listener.');
  try { await telemetry.shutdown(); } finally { process.exitCode = 1; if (process.connected) process.disconnect(); }
});
