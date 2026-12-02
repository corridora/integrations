'use strict';

const assert = require('node:assert/strict');
const http = require('node:http');
const path = require('node:path');
const { fork } = require('node:child_process');
const { randomBytes } = require('node:crypto');

const SERVICE = 'corridora-express-verification';
const TEST_HEADER = 'local-test-key-not-a-real-credential';
const ROUTES = ['/v1/traces', '/v1/logs', '/v1/metrics'];

function attributes(values = []) {
  return Object.fromEntries(values.map(({ key, value }) => [key,
    value.stringValue ?? value.intValue ?? value.doubleValue ?? value.boolValue]));
}

function records(batches, collection, scopes, recordsKey) {
  return batches.flatMap((batch) => (batch[collection] || []).flatMap((resource) =>
    (resource[scopes] || []).flatMap((scope) => (scope[recordsKey] || []).map((record) => ({
      resource: attributes(resource.resource?.attributes), scope: scope.scope?.name, record,
    })))));
}

function validate(captured, expected) {
  for (const route of ROUTES) assert.ok(captured[route].length > 0, 'No OTLP request arrived at ' + route);
  const spans = records(captured['/v1/traces'], 'resourceSpans', 'scopeSpans', 'spans');
  const logs = records(captured['/v1/logs'], 'resourceLogs', 'scopeLogs', 'logRecords');
  const metrics = records(captured['/v1/metrics'], 'resourceMetrics', 'scopeMetrics', 'metrics');
  for (const signal of [spans, logs, metrics]) {
    assert.ok(signal.length > 0, 'An exported signal envelope contains no records.');
    for (const entry of signal) {
      assert.equal(entry.resource['service.name'], SERVICE, 'Signal service identity differs.');
      assert.equal(entry.resource['service.version'], 'recipe-test', 'Signal release identity differs.');
      assert.equal(entry.resource['deployment.environment.name'], 'test', 'Signal environment differs.');
    }
  }
  for (const request of expected) {
    const server = spans.find(({ record }) => record.kind === 2 && record.traceId === request.traceId && attributes(record.attributes)['http.route'] === request.route);
    assert.ok(server, 'No real HTTP SERVER span for ' + request.route);
    assert.equal(server.record.parentSpanId, request.parentSpanId, 'Incoming W3C trace context was not continued.');
    assert.ok(BigInt(server.record.endTimeUnixNano) > BigInt(server.record.startTimeUnixNano), 'Server span has no positive duration.');
    const serverAttributes = attributes(server.record.attributes);
    assert.equal(Number(serverAttributes['http.response.status_code'] ?? serverAttributes['http.status_code']), request.status);
    if (request.status === 503) assert.equal(server.record.status?.code, 2, 'Failure server span did not report error status.');
    const event = logs.find(({ record }) => record.body?.stringValue === request.event && record.traceId === request.traceId);
    assert.ok(event, 'No correlated application log for ' + request.route);
    assert.ok(spans.some(({ record }) => record.traceId === event.record.traceId && record.spanId === event.record.spanId), 'Log span ID does not refer to an exported span.');
    assert.equal(event.record.severityNumber, request.status === 503 ? 17 : 9);
    assert.equal(attributes(event.record.attributes)['http.route'], request.route);
    const count = metrics.filter(({ record }) => record.name === 'corridora.example.requests')
      .flatMap(({ record }) => record.sum?.dataPoints || [])
      .filter((point) => attributes(point.attributes)['http.route'] === request.route && Number(attributes(point.attributes)['http.response.status_code']) === request.status);
    assert.ok(count.some((point) => Number(point.asDouble ?? point.asInt) >= 1), 'No request counter point for ' + request.route);
  }
  return { spans: spans.length, logs: logs.length, metricRecords: metrics.length };
}

async function withTimeout(promise, milliseconds, message) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(message)), milliseconds);
    })]);
  } finally { clearTimeout(timer); }
}

async function verify() {
  const captured = Object.fromEntries(ROUTES.map((route) => [route, []]));
  const captureErrors = [];
  const receiver = http.createServer((request, response) => {
    const chunks = [];
    let size = 0;
    request.on('data', (chunk) => {
      size += chunk.length;
      if (size > 5 * 1024 * 1024) { captureErrors.push('Oversized local OTLP payload.'); request.destroy(); }
      else chunks.push(chunk);
    });
    request.on('end', () => {
      try {
        assert.equal(request.method, 'POST');
        assert.ok(ROUTES.includes(request.url), 'Unexpected local export path.');
        assert.match(request.headers['content-type'] || '', /^application\/json(?:;|$)/i);
        assert.equal(request.headers['x-corridora-key'], TEST_HEADER, 'Exporter did not send the configured test header.');
        assert.ok(!request.headers['content-encoding'] || request.headers['content-encoding'] === 'identity', 'Unexpected compressed test payload.');
        captured[request.url].push(JSON.parse(Buffer.concat(chunks).toString('utf8')));
        response.writeHead(200, { 'Content-Type': 'application/json' });
        response.end('{}');
      } catch (error) {
        captureErrors.push(error.message);
        response.writeHead(400);
        response.end();
      }
    });
  });
  await new Promise((resolve, reject) => { receiver.once('error', reject); receiver.listen(0, '127.0.0.1', resolve); });
  let child;
  let exited;
  let stderr = '';
  try {
    // Do not inherit real OTLP endpoints, credentials, proxy settings, NODE_OPTIONS,
    // or resource metadata. This test can export only to its loopback receiver.
    child = fork(path.join(__dirname, 'app.cjs'), [], {
      execArgv: ['--require', path.join(__dirname, 'instrumentation.cjs')],
      cwd: __dirname,
      env: {
        PATH: process.env.PATH || '',
        NODE_ENV: 'test',
        HOST: '127.0.0.1',
        PORT: '0',
        OTEL_SERVICE_NAME: SERVICE,
        OTEL_RESOURCE_ATTRIBUTES: 'service.version=recipe-test,deployment.environment.name=test',
        OTEL_EXPORTER_OTLP_ENDPOINT: 'http://127.0.0.1:' + receiver.address().port,
        OTEL_EXPORTER_OTLP_PROTOCOL: 'http/json',
        OTEL_EXPORTER_OTLP_HEADERS: 'X-CORRIDORA-KEY=' + TEST_HEADER,
        OTEL_EXPORTER_OTLP_TIMEOUT: '3000',
        OTEL_TRACES_SAMPLER: 'parentbased_always_on',
        // Long intervals make SIGTERM's final drain essential to this test.
        OTEL_BSP_SCHEDULE_DELAY: '60000',
        OTEL_BLRP_SCHEDULE_DELAY: '60000',
        OTEL_METRIC_EXPORT_INTERVAL: '60000',
        OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE: 'cumulative',
      },
      stdio: ['ignore', 'pipe', 'pipe', 'ipc'],
    });
    child.stdout.resume();
    child.stderr.on('data', (chunk) => { stderr = (stderr + chunk.toString()).slice(-4000); });
    exited = new Promise((resolve) => child.once('exit', (code, signal) => resolve({ code, signal })));
    const ready = await withTimeout(Promise.race([
      new Promise((resolve, reject) => {
        child.once('error', reject);
        child.on('message', (message) => { if (message?.type === 'ready') resolve(message); });
      }),
      exited.then(() => { throw new Error('Example exited before starting. ' + stderr); }),
    ]), 15000, 'Example did not start within 15 seconds.');
    const expected = [];
    for (const [route, status, event] of [['/work', 200, 'request.completed'], ['/fail', 503, 'request.failed']]) {
      const traceId = randomBytes(16).toString('hex');
      const parentSpanId = randomBytes(8).toString('hex');
      const response = await fetch('http://127.0.0.1:' + ready.port + route, {
        headers: { traceparent: '00-' + traceId + '-' + parentSpanId + '-01' },
        signal: AbortSignal.timeout(5000),
      });
      assert.equal(response.status, status);
      assert.equal((await response.json()).traceId, traceId, 'Application did not observe propagated trace context.');
      expected.push({ route, status, event, traceId, parentSpanId });
    }
    child.kill('SIGTERM');
    const exit = await withTimeout(exited, 15000, 'Example did not drain and shut down.');
    assert.equal(exit.code, 0, 'Example shutdown failed. ' + stderr);
    assert.equal(exit.signal, null, 'Example was terminated before completing graceful shutdown.');
    assert.deepEqual(captureErrors, [], 'Local OTLP intake rejected a request.');
    const counts = validate(captured, expected);
    // Demonstrate that an HTTP 200 alone cannot turn missing telemetry into a pass.
    assert.throws(() => validate({ ...captured, '/v1/logs': [] }, expected), /No OTLP request/);
    return {
      status: 'passed', verification: 'local-otlp-http-json-capture',
      runtime: process.version, service: SERVICE, requests: expected.length,
      ...counts, traceIds: expected.map((request) => request.traceId),
      gracefulShutdown: true, storedInCorridora: false,
    };
  } finally {
    if (child && child.exitCode === null && child.signalCode === null) child.kill('SIGKILL');
    if (exited) await withTimeout(exited, 3000, 'Could not clean up child process.').catch(() => {});
    receiver.closeAllConnections();
    await new Promise((resolve) => receiver.close(resolve));
  }
}

if (require.main === module) verify()
  .then((record) => console.log(JSON.stringify(record, null, 2)))
  .catch((error) => { console.error('Recipe verification failed: ' + error.message); process.exitCode = 1; });

module.exports = { verify };
