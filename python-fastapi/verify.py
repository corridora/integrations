"""Verify real OTLP/HTTP protobuf from a real local FastAPI request.

No external endpoint, account, ingest credential, or Collector is required.
Exit 0 means all assertions passed; any missing/malformed signal exits nonzero.
"""

import argparse
import gzip
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest, ExportLogsServiceResponse,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest, ExportMetricsServiceResponse,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest, ExportTraceServiceResponse,
)

SERVICE = "corridora-fastapi-verification"
TRACE_ID = "1a234567890123456789012345678901"
PARENT_ID = "1234567890123456"
FAKE_KEY = "local-verification-only-not-a-credential"
TYPES = {
    "/v1/traces": (ExportTraceServiceRequest, ExportTraceServiceResponse),
    "/v1/logs": (ExportLogsServiceRequest, ExportLogsServiceResponse),
    "/v1/metrics": (ExportMetricsServiceRequest, ExportMetricsServiceResponse),
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def attributes(values):
    return {item.key: getattr(item.value, item.value.WhichOneof("value")) for item in values}


class CaptureServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), CaptureHandler)
        self.batches = []
        self.errors = []
        self.lock = threading.Lock()


class CaptureHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        try:
            require(self.path in TYPES, "Unexpected OTLP path")
            require(self.headers.get("X-CORRIDORA-KEY") == FAKE_KEY, "Ingest header missing")
            require(self.headers.get("Content-Type") == "application/x-protobuf", "Not protobuf")
            length = int(self.headers.get("Content-Length", "0"))
            require(0 < length < 2_000_000, "Unexpected payload size")
            body = self.rfile.read(length)
            encoding = self.headers.get("Content-Encoding", "")
            require(encoding in ("", "gzip"), "Unsupported compression")
            if encoding == "gzip":
                body = gzip.decompress(body)
            request_type, response_type = TYPES[self.path]
            message = request_type.FromString(body)
            with self.server.lock:
                self.server.batches.append((self.path, message))
            response = response_type().SerializeToString()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
        except Exception as error:
            with self.server.lock:
                self.server.errors.append(str(error))
            self.send_error(400, "Capture validation failed")


def check_batches(server, expected_service):
    require(not server.errors, "Capture errors: " + "; ".join(server.errors))
    spans, logs, metrics = [], [], []
    for path, message in server.batches:
        if path == "/v1/traces":
            for resource in message.resource_spans:
                require(attributes(resource.resource.attributes).get("service.name") == expected_service,
                        "Trace service.name does not match expected service")
                for scope in resource.scope_spans:
                    spans.extend(scope.spans)
        elif path == "/v1/logs":
            for resource in message.resource_logs:
                require(attributes(resource.resource.attributes).get("service.name") == expected_service,
                        "Log service.name does not match expected service")
                for scope in resource.scope_logs:
                    logs.extend(scope.log_records)
        elif path == "/v1/metrics":
            for resource in message.resource_metrics:
                require(attributes(resource.resource.attributes).get("service.name") == expected_service,
                        "Metric service.name does not match expected service")
                for scope in resource.scope_metrics:
                    metrics.extend(scope.metrics)

    requests = [span for span in spans if span.name == "GET /work" and span.kind == 2]
    require(len(requests) == 1, "Expected exactly one automatically instrumented /work SERVER span")
    span = requests[0]
    require(span.trace_id.hex() == TRACE_ID, "Incoming W3C traceparent was not continued")
    require(span.parent_span_id.hex() == PARENT_ID, "Remote parent span is missing")
    require(span.end_time_unix_nano > span.start_time_unix_nano > 0, "Invalid span timestamps")
    attrs = attributes(span.attributes)
    require(attrs.get("http.route") == "/work", "Request route missing from span")
    require(attrs.get("http.request.method", attrs.get("http.method")) == "GET", "Request method missing")
    require(attrs.get("http.response.status_code", attrs.get("http.status_code")) == 200, "Response status missing")
    require(not any(key.startswith(("http.request.header.", "http.response.header.")) for key in attrs),
            "HTTP headers were captured despite the recipe's explicit opt-out")

    matched_logs = [record for record in logs if record.body.string_value == "Recipe request completed"]
    require(len(matched_logs) == 1, "Expected one actual bridged application log record")
    record = matched_logs[0]
    require(record.trace_id == span.trace_id and record.span_id == span.span_id,
            "Application log is not correlated with its request span")
    require(record.severity_number == 9 and record.time_unix_nano > 0, "Log severity/timestamp missing")
    require(attributes(record.attributes).get("event.name") == "demo.request.completed",
            "Structured log attributes missing")

    counters = [metric for metric in metrics if metric.name == "demo.requests"]
    require(counters, "Actual demo.requests metric is missing")
    points = [point for metric in counters for point in metric.sum.data_points]
    require(all(metric.sum.is_monotonic for metric in counters), "Request counter is not monotonic")
    require(any(attributes(point.attributes).get("http.route") == "/work"
                and getattr(point, point.WhichOneof("value")) == 1 for point in points),
            "Request counter lacks the /work increment")
    return len(spans), len(logs), len(metrics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-service", default=SERVICE,
                        help="Independent expected identity; a wrong value must fail verification")
    args = parser.parse_args()
    server = CaptureServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # Select a currently unused loopback port; the subprocess binds it immediately.
    with socket.socket() as app_socket:
        app_socket.bind(("127.0.0.1", 0))
        app_port = app_socket.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith("OTEL_")}
    env.update({
        "OTEL_SERVICE_NAME": SERVICE,
        "OTEL_RESOURCE_ATTRIBUTES": "service.version=recipe-1,deployment.environment.name=test",
        "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{server.server_port}",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_HEADERS": f"X-CORRIDORA-KEY={FAKE_KEY}",
        "OTEL_EXPORTER_OTLP_TIMEOUT": "3",
        # Long intervals deliberately make successful delivery depend on shutdown.
        "OTEL_BSP_SCHEDULE_DELAY": "3600000",
        "OTEL_BLRP_SCHEDULE_DELAY": "3600000",
        "OTEL_METRIC_EXPORT_INTERVAL": "3600000",
        "OTEL_TRACES_SAMPLER": "parentbased_always_on",
        # The app's explicit no-capture rules must override stale environment rules.
        "OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_REQUEST": ".*",
        "OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_RESPONSE": ".*",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    process = None
    with tempfile.TemporaryFile(mode="w+t") as output:
        try:
            process = subprocess.Popen([
                sys.executable, "-m", "uvicorn", "app:create_app", "--factory",
                "--host", "127.0.0.1", "--port", str(app_port), "--no-access-log",
                "--timeout-graceful-shutdown", "10",
            ], cwd=Path(__file__).resolve().parent, env=env, stdout=output, stderr=subprocess.STDOUT)
            client = build_opener(ProxyHandler({}))
            base = f"http://127.0.0.1:{app_port}"
            deadline = time.monotonic() + 15
            while True:
                require(process.poll() is None, "Application exited before readiness")
                try:
                    with client.open(base + "/health", timeout=1) as response:
                        require(response.status == 200, "Health request failed")
                    break
                except (URLError, TimeoutError):
                    require(time.monotonic() < deadline, "Application readiness timed out")
                    time.sleep(0.05)
            request = Request(base + "/work", headers={
                "traceparent": f"00-{TRACE_ID}-{PARENT_ID}-01",
                "Authorization": "Bearer synthetic-test-value",
            })
            with client.open(request, timeout=5) as response:
                require(response.status == 200, "Work request failed")
                result = json.load(response)
            require(result == {"ok": True, "trace_id": TRACE_ID}, "Request has no propagated trace context")
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=20)
            # Uvicorn re-raises its handled signal after graceful lifespan shutdown.
            require(process.returncode in (0, -signal.SIGTERM), "Application shutdown failed")
            output.seek(0)
            lifecycle = output.read()
            require("Application shutdown complete" in lifecycle, "Lifespan shutdown did not complete")
            counts = check_batches(server, args.expect_service)
            print(f"PASS: decoded OTLP protobuf; spans={counts[0]}, logs={counts[1]}, metrics={counts[2]}")
            print("PASS: request/parent context, service identity, correlated log, counter, header and shutdown flush")
            print("Versions: Python=" + sys.version.split()[0] + ", " + ", ".join(
                f"{package}={version(package)}" for package in (
                    "fastapi", "uvicorn", "opentelemetry-sdk", "opentelemetry-instrumentation-fastapi"
                )))
        except Exception:
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            output.seek(0)
            print(output.read(), file=sys.stderr)
            raise
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
