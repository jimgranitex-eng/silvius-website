"""Origin compatibility shim

This module ensures hosting environments that expect `origin_app:app`
will receive the canonical Flask application exported from `app.py`.

It intentionally imports `app` from `app.py` and exposes it at module
level as `app`. If the import fails, the traceback is printed and the
exception is re-raised so deployment logs show the root cause.
"""
import traceback

try:
    # Import the canonical Flask application defined in app.py
    from app import app  # type: ignore
except Exception:
    # Surface the traceback in deploy logs to aid debugging
    traceback.print_exc()
    raise
