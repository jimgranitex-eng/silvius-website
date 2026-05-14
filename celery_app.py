"""
Celery scaffolding for Empire Agent Fleet.
Non-destructive scaffold: safety checks use Redis keys (can be managed by admin UI or env vars).
Install: pip install "celery[redis]" redis
Start worker (example):
  export REDIS_URL=redis://localhost:6379/0
  celery -A celery_app worker --loglevel=info --concurrency=4

Fill TODOs with production-grade scraping, proxy rotation, and provider integration.
"""
import os
import time
import json
from celery import Celery
from celery.signals import task_prerun
import redis

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
redis_client = redis.from_url(REDIS_URL)

celery_app = Celery("empire_agents", broker=REDIS_URL, backend=REDIS_URL)


def _load_app_helpers():
    from app import seed_reservoir_if_empty, fetch_one, execute_sql, delivery_agent_send
    return seed_reservoir_if_empty, fetch_one, execute_sql, delivery_agent_send

# Safety defaults (can be overridden by setting Redis keys or env vars)
DEFAULT_RATE_PER_MIN = int(os.environ.get("AGENT_RATE_PER_MIN", "100"))
DEFAULT_DAILY_QUOTA = int(os.environ.get("AGENT_DAILY_QUOTA", "0"))  # 0 = unlimited


def _circuit_ok():
    """Master circuit breaker stored in Redis as key `circuit_breaker` (0 = off)."""
    val = redis_client.get("circuit_breaker")
    if val is None:
        return True
    return val != b"0"


def can_execute(agent_type: str) -> bool:
    if not _circuit_ok():
        return False

    # daily quota
    daily_quota = int(redis_client.get("daily_quota") or DEFAULT_DAILY_QUOTA)
    if daily_quota > 0:
        today_count = int(redis_client.get("daily_count") or 0)
        if today_count >= daily_quota:
            return False

    # per-agent rate limit (simple sliding window: incr with 60s TTL)
    rate_key = f"rate:{agent_type}"
    rate_limit = int(redis_client.get("rate_per_min") or DEFAULT_RATE_PER_MIN)
    cur = redis_client.incr(rate_key, 1)
    if cur == 1:
        redis_client.expire(rate_key, 60)
    if cur > rate_limit:
        return False

    return True


@task_prerun.connect
def task_prerun_handler(sender=None, task_id=None, task=None, **kwargs):
    """Called before any task runs — enforce safety gate.

    `sender` is the task name.
    """
    task_name = sender.name if hasattr(sender, "name") else str(sender)
    # Use simple mapping: tasks starting with 'scout' -> agent_type 'scout'
    if task_name.startswith("celery_app.scout_agent_task"):
        agent_type = "scout"
    elif task_name.startswith("celery_app.enrich_agent_task"):
        agent_type = "enrich"
    elif task_name.startswith("celery_app.sales_agent_task"):
        agent_type = "sales"
    else:
        agent_type = "generic"

    if not can_execute(agent_type):
        raise Exception("SAFETY_HALT: circuit open or quota/rate-limited")


# Import local lead discovery module (scaffold)
try:
    from lead_discovery import discover_leads, calculate_lead_score
except Exception:
    # Fallback stubs if module not yet available
    def discover_leads(vertical, geo):
        return []

    def calculate_lead_score(lead):
        return 50


# Simple helper to push enriched leads to the queue
@celery_app.task(bind=True)
def scout_agent_task(self, target_vertical: str, geo: str, limit: int = 10):
    """Scout task: discover leads and enqueue enrichment tasks.

    This task should be lightweight: it discovers leads and queues them for
    verification/enrichment rather than sending emails directly.
    """
    try:
        leads = discover_leads(vertical=target_vertical, geo=geo) or []
        leads = leads[:limit]
        for lead in leads:
            enrich_agent_task.delay(lead)
        return {"found": len(leads)}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=60, max_retries=3)


@celery_app.task(bind=True)
def enrich_agent_task(self, lead: dict):
    """Enrich and score leads. High-score leads are forwarded to sales task.

    Keep enrichment idempotent and record audit entries separately.
    """
    try:
        score = calculate_lead_score(lead)
        lead.setdefault("score", score)
        # Only forward hot leads to sales (threshold can be tuned)
        if score >= int(os.environ.get("LEAD_SCORE_THRESHOLD", "70")):
            sales_agent_task.delay(lead, score)
        return {"enriched": True, "score": score}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=30, max_retries=2)


@celery_app.task(bind=True)
def sales_agent_task(self, lead: dict, score: float):
    """Sales/closer task: generate personalized pitch and send via Resend.

    This task should call a dedicated send_compliant_email helper which records
    audit entries and delivery metadata.
    """
    # Safety quick-check inside task (extra guard)
    if not can_execute("sales"):
        return {"status": "blocked_by_safety"}

    # TODO: hook into your AI content generator and Resend integration
    html = f"<p>Hi {lead.get('name','there')}, here is a tailored brief for you.</p>"

    # Attempt to POST to the control-plane delivery endpoint (or implement direct Resend here)
    resend_api = os.environ.get("RESEND_API_KEY")
    if not resend_api:
        # In staging, just log to Redis for inspection
        redis_client.rpush("outbound_debug", json.dumps({"to": lead.get('email'), "html": html, "score": score}))
        return {"sent": False, "reason": "no_resend_key"}

    # Minimal direct send via requests (keep small; production should use a shared sender pool)
    import requests
    from datetime import datetime

    from_address = os.environ.get("SENDER_EMAIL", "onboarding@resend.dev")
    display_name = os.environ.get("SENDER_DISPLAY_NAME", "Silvius Empire")
    payload = {
        "from": f"{display_name} <{from_address}>",
        "to": lead.get("email"),
        "subject": f"A brief for {lead.get('company', 'you')}",
        "html": html,
    }
    headers = {"Authorization": f"Bearer {resend_api}", "Content-Type": "application/json"}

    try:
        r = requests.post("https://api.resend.com/emails", json=payload, headers=headers, timeout=20)
        ok = r.status_code in (200, 201)
        # Track daily_count for quota purposes
        if ok:
            redis_client.incr("daily_count", 1)
        return {"sent": ok, "status_code": r.status_code, "text": (r.text or '')[:200]}
    except Exception as e:
        return {"sent": False, "error": str(e)}


@celery_app.task(bind=True)
def seed_content_task(self, topic: str = "General Market Radar"):
    """Populate the content reservoir for a topic using the main app helpers."""
    try:
        seed_reservoir_if_empty, fetch_one, _, _ = _load_app_helpers()
        seed_reservoir_if_empty(topic)
        row = fetch_one(
            "SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0",
            (topic,),
        )
        count = int(row[0]) if row else 0
        return {"ok": True, "topic": topic, "unused_articles": count}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=60, max_retries=2)


@celery_app.task(bind=True)
def deliver_issue_task(self, target_email: str, topic: str = "General Market Radar"):
    """Send the next available issue to a subscriber using the shared delivery helper."""
    try:
        seed_reservoir_if_empty, fetch_one, execute_sql, delivery_agent_send = _load_app_helpers()
        seed_reservoir_if_empty(topic)
        row = fetch_one(
            "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
            (topic,),
        )
        if not row:
            return {"ok": False, "reason": "tank_empty", "topic": topic}

        article_id = int(row[0])
        html = row[1] or "<p>Your briefing is ready.</p>"
        execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
        sent = delivery_agent_send(target_email, f"Silvius Issue #{article_id}", html)
        if sent:
            execute_sql(
                "INSERT OR IGNORE INTO subscriber_issues (email, article_id, sent_at) VALUES (?, ?, ?)",
                (target_email, article_id, time.strftime("%Y-%m-%d %H:%M:%S")),
                commit=True,
            )
        return {"ok": bool(sent), "topic": topic, "article_id": article_id, "target_email": target_email}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=45, max_retries=2)
