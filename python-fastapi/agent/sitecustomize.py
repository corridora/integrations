"""Load collection before the existing Uvicorn application imports FastAPI."""
import os
import runpy

previous = os.environ.get("CORRIDORA_PYTHON_SYSTEM_SITECUSTOMIZE")
if previous:
    runpy.run_path(previous)

from opentelemetry.instrumentation.auto_instrumentation import initialize
initialize()
