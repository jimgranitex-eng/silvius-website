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

# Celery Beat Schedule — periodic tasks
celery_app.conf.beat_schedule = {
    'trial-expiry-check': {
        'task': 'celery_app.check_trial_expiries',
        'schedule': 86400.0,  # Daily
        'options': {'hour': 8, 'minute': 0},  # 08:00 UTC
    },
    'reservoir-refill': {
        'task': 'celery_app.seed_content_task',
        'schedule': 21600.0,  # Every 6 hours
        'args': ('General',),
    },
}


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


# ============================================================
# A++ TRIAL DRIP SEQUENCE — Celery Tasks
# ============================================================

def _render_trial_template(day: int, topic: str, email: str, trial_expires_at: str = None) -> tuple[str, str]:
    """Render day-specific trial email. Returns (subject, html_body)."""
    from app import (
        CURRENT_ENGINE_VERSION, FORENSIC_AUDIT_STAMP, _sign_token,
        render_template, datetime
    )
    
    day_config = {
        0: {
            "subject": f"Welcome to Silvius — Your {topic.capitalize()} Trial Starts Now",
            "template": "trial_day_0_welcome.html",
            "preview": "Your 3-day intelligence trial has begun",
        },
        1: {
            "subject": f"Day 1: {topic.capitalize()} Intelligence Briefing",
            "template": "trial_day_1_deepdive.html",
            "preview": "Deep dive into your sector",
        },
        2: {
            "subject": f"Day 2: {topic.capitalize()} — Actionable Signals",
            "template": "trial_day_2_signals.html",
            "preview": "High-signal opportunities detected",
        },
        3: {
            "subject": f"⚠️ Day 3: Your {topic.capitalize()} Trial Ends Tonight",
            "template": "trial_day_3_expiry.html",
            "preview": "Last chance to lock in trial pricing",
        },
    }
    
    cfg = day_config.get(day, day_config[0])
    
    # Get article content
    seed_reservoir_if_empty, fetch_one, execute_sql, _ = _load_app_helpers()
    seed_reservoir_if_empty(topic)
    row = fetch_one(
        "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
        (topic,),
    )
    if not row:
        return cfg["subject"], f"<p>Trial content for {topic} is being prepared. Check back shortly.</p>"
    
    article_id = int(row[0])
    content_html = row[1] or "<p>Your briefing is ready.</p>"
    execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
    
    # Inject placeholders
    final_body = (content_html
        .replace('{{ article_id }}', str(article_id))
        .replace('{{ engine_version }}', CURRENT_ENGINE_VERSION)
        .replace('{{ audit_stamp }}', FORENSIC_AUDIT_STAMP)
        .replace('{{ issue_date }}', datetime.datetime.now().strftime('%B %d, %Y'))
        .replace('[[ARTICLE_ID]]', str(article_id))
    )
    
    # Generate token
    try:
        token = _sign_token(email, str(article_id))
    except Exception:
        token = ''
    
    # Render template
    try:
        html_body = render_template(
            cfg["template"],
            topic=topic,
            user_email=email,
            main_content=final_body,
            token=token,
            plan='trial',
            article_id=article_id,
            engine_version=CURRENT_ENGINE_VERSION,
            audit_stamp=FORENSIC_AUDIT_STAMP,
            issue_date=datetime.datetime.now().strftime('%B %d, %Y'),
            trial_expires_at=trial_expires_at,
            day_number=day,
        )
    except Exception:
        html_body = final_body
    
    return cfg["subject"], html_body


@celery_app.task(bind=True, max_retries=3, default_retry_delay=300)
def send_trial_day_email(self, email: str, topic: str, day: int, trial_expires_at: str = None):
    """Send a specific day's trial email (0=welcome, 1,2,3=drip)."""
    # Safety gate
    if not can_execute("delivery"):
        raise self.retry(exc=Exception("SAFETY_HALT: delivery circuit open"), countdown=60)
    
    try:
        subject, html_body = _render_trial_template(day, topic, email, trial_expires_at)
        
        # Import here to avoid circular
        from app import delivery_agent_send
        sent = delivery_agent_send(email, subject, html_body)
        
        # Audit log
        seed_reservoir_if_empty, fetch_one, execute_sql, _ = _load_app_helpers()
        execute_sql(
            "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
            (f"send_trial_day_{day}", f"Sent day {day} trial email to {email}"), commit=True
        )
        
        # Track daily count for quota
        if sent:
            redis_client.incr("daily_count", 1)
        
        return {"ok": bool(sent), "day": day, "email": email, "topic": topic}
    except Exception as exc:
        logger = __import__('logging').getLogger('silvius.celery')
        logger.warning(f"Trial day {day} email failed for {email}: {exc}")
        raise self.retry(exc=exc, countdown=300, max_retries=3)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=60)
def schedule_trial_sequence(self, email: str, topic: str, trial_expires_at: str = None):
    """Enqueue the full 4-email trial sequence (Day 0 immediate, Days 1-3 at 24h intervals)."""
    try:
        # Day 0: Welcome (immediate)
        send_trial_day_email.apply_async(args=[email, topic, 0, trial_expires_at], countdown=0)
        
        # Day 1: Deep Dive (+24h)
        send_trial_day_email.apply_async(args=[email, topic, 1, trial_expires_at], countdown=86400)
        
        # Day 2: Signals (+48h)
        send_trial_day_email.apply_async(args=[email, topic, 2, trial_expires_at], countdown=172800)
        
        # Day 3: Expiry Warning (+72h, morning of expiry)
        send_trial_day_email.apply_async(args=[email, topic, 3, trial_expires_at], countdown=259200)
        
        # Audit
        seed_reservoir_if_empty, fetch_one, execute_sql, _ = _load_app_helpers()
        execute_sql(
            "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
            ("schedule_trial_sequence", f"Scheduled 4-email trial sequence for {email} ({topic})"), commit=True
        )
        
        return {"ok": True, "email": email, "topic": topic, "sequence": [0, 1, 2, 3]}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=60, max_retries=2)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=300)
def check_trial_expiries(self):
    """Daily task (08:00 UTC) — find trials expiring tomorrow and send final reminder."""
    try:
        from app import execute_sql, fetch_one
        import datetime
        
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        
        expiring = execute_sql("""
            SELECT email, topic_preference, trial_expires_at 
            FROM subscribers 
            WHERE status = 'trial' 
              AND date(trial_expires_at) = date(?)
              AND last_newsletter_sent_at IS NOT NULL
        """, (tomorrow,)) or []
        
        count = 0
        for sub in expiring:
            send_trial_day_email.apply_async(
                args=[sub['email'], sub['topic_preference'] or 'General', 3, sub['trial_expires_at']],
                countdown=0  # Send immediately (morning of expiry day)
            )
            count += 1
        
        if count > 0:
            seed_reservoir_if_empty, _, execute_sql, _ = _load_app_helpers()
            execute_sql(
                "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
                ("check_trial_expiries", f"Sent {count} trial expiry reminders"), commit=True
            )
        
        return {"ok": True, "expiring_tomorrow": count}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=300, max_retries=2)
