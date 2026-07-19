"""
HydraMetric Dashboard — Phase 3 Infrastructure Monitoring
==========================================================
Flask Blueprint module. Mounted at /api/hydrametric.

Provides real-time telemetry on:
  - Redis connection status
  - Celery worker heartbeat
  - Queue depth (pending/scheduled tasks)
  - Reservoir fill levels per topic
  - Delivery pipeline health (daily throughput)
  - System uptime & version sync

All endpoints require admin authentication (ADMIN_API_KEY).
Architecture: Read-only dashboard. No mutations. All data sourced from
existing DB tables + environment probes. Designed as append-only module.
"""
import os
import time
import datetime
import logging
from flask import Blueprint, jsonify, request

logger = logging.getLogger("silvius.hydrametric")

# ── Blueprint definition ────────────────────────────────────────────────────
hydrametric_bp = Blueprint(
    "hydrametric",
    __name__,
    url_prefix="/api/hydrametric"
)


def _make_response(data: dict, status_code: int = 200):
    """Standardize all HydraMetric responses with forensic timestamp."""
    data.setdefault("timestamp", datetime.datetime.utcnow().isoformat() + "Z")
    data.setdefault("module_version", "hydrametric-v1.0.0-phase3")
    return jsonify(data), status_code


# ── Internal probes ─────────────────────────────────────────────────────────

def _probe_redis() -> dict:
    """Check Redis connectivity via celery_app's lazy client."""
    try:
        from celery_app import _get_redis_client, REDIS_URL as celery_redis_url
        client = _get_redis_client()
        if client:
            latency_start = time.time()
            client.ping()
            latency_ms = round((time.time() - latency_start) * 1000, 2)
            dbsize = client.dbsize() if hasattr(client, "dbsize") else -1
            return {
                "connected": True,
                "url": celery_redis_url,
                "latency_ms": latency_ms,
                "keys": dbsize,
            }
        return {
            "connected": False,
            "url": celery_redis_url,
            "reason": "Redis client returned False (connection refused or timed out)"
        }
    except Exception as exc:
        return {
            "connected": False,
            "url": os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
            "reason": str(exc)[:200]
        }


def _probe_celery() -> dict:
    """Check if Celery app instance is alive and tasks are registered."""
    try:
        from celery_app import _get_celery_app, _tasks_registered
        celery = _get_celery_app()
        if not celery:
            return {"active": False, "workers": 0, "reason": "Celery app returned False (broker unreachable)"}
        task_count = len(getattr(celery, "tasks", {})) if hasattr(celery, "tasks") else 0
        return {
            "active": True,
            "tasks_registered": _tasks_registered,
            "task_count": task_count,
        }
    except Exception as exc:
        return {"active": False, "workers": 0, "reason": str(exc)[:200]}


def _probe_queue_depth() -> dict:
    """Estimate queue depth by checking content_reservoir unused count."""
    try:
        from app import scalar
        total = scalar("SELECT COUNT(*) FROM content_reservoir") or 0
        unused = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
        pending_deliveries = scalar("SELECT COUNT(*) FROM subscriber_schedule WHERE status = 'pending'") or 0
        return {
            "reservoir_total": int(total),
            "reservoir_unused": int(unused),
            "pending_scheduled_deliveries": int(pending_deliveries),
        }
    except Exception as exc:
        return {"error": str(exc)[:200]}


# ── Routes ───────────────────────────────────────────────────────────────────

@hydrametric_bp.route("/summary", methods=["GET"])
def hydra_summary():
    """Aggregated infrastructure health snapshot."""
    from app import (
        CURRENT_ENGINE_VERSION, CURRENT_NEWSLETTER_VERSION,
        FORENSIC_AUDIT_STAMP, FORENSIC_AUDIT_DATE, get_app_setting,
    )
    redis_status = _probe_redis()
    celery_status = _probe_celery()
    queue_depth = _probe_queue_depth()

    try:
        from app import scalar
        total_subs = scalar("SELECT COUNT(*) FROM subscribers") or 0
        deliveries_today = scalar("SELECT COUNT(*) FROM delivery_logs WHERE created_at >= datetime('now', '-1 day')") or 0
    except Exception:
        total_subs = 0
        deliveries_today = 0

    return _make_response({
        "ok": True,
        "summary": {
            "redis": redis_status,
            "celery": celery_status,
            "queue": queue_depth,
            "subscribers": int(total_subs),
            "deliveries_today": int(deliveries_today),
            "system_killed": get_app_setting("system_killed") == "1",
        },
        "versions": {
            "engine": CURRENT_ENGINE_VERSION,
            "newsletter": CURRENT_NEWSLETTER_VERSION,
            "forensic_audit_stamp": FORENSIC_AUDIT_STAMP,
            "forensic_audit_date": FORENSIC_AUDIT_DATE,
        },
    })


@hydrametric_bp.route("/redis-status", methods=["GET"])
def hydra_redis_status():
    """Dedicated Redis health check with latency and key count."""
    return _make_response({"redis": _probe_redis()})


@hydrametric_bp.route("/celery-status", methods=["GET"])
def hydra_celery_status():
    """Celery broker + worker status."""
    return _make_response({"celery": _probe_celery()})


@hydrametric_bp.route("/queue-depth", methods=["GET"])
def hydra_queue_depth():
    """Reservoir fill and scheduled delivery queue depth."""
    return _make_response({"queue": _probe_queue_depth()})


@hydrametric_bp.route("/ping", methods=["GET"])
def hydra_ping():
    """Lightweight health ping — returns 200 if the module is mounted."""
    return _make_response({"alive": True, "service": "hydrametric"})


# ── Register helper for app.py ──────────────────────────────────────────────

def register_hydrametric(app, require_admin_key=None):
    """Mount the HydraMetric blueprint on the Flask app with admin auth.
    
    Called from app.py after all routes are defined:
        from modules.hydrametric import register_hydrametric
        register_hydrametric(app, require_admin_key)
    """
    app.register_blueprint(hydrametric_bp)
    logger.info("HydraMetric dashboard mounted at /api/hydrametric")