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
import logging

from celery import Celery
from celery.signals import task_prerun

logger = logging.getLogger(__name__)

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")


# --- Send integrity A-2 (Fix-It-All Desk B, 2026-12-10) --------------
# The Celery trial drip used to send with NO pre-check and write NO
# per-send ledger — three enqueuers could double-fire a day, and the
# 09:30 safety net's guard read a ledger (subscriber_issues) the drip
# never wrote. The helpers below are the drip's pre-check + ledger
# write; the ledger write is defensive over the T360-2 schema race
# (send_integrity.write_trial_ledger inspects the live columns and
# writes whichever subscriber_issues shape the book carries).

def _trial_subject_for(day: int, topic: str) -> str:
    """The exact subject _render_trial_template will produce for a
    day — computed WITHOUT rendering, so the already-sent pre-check can
    run before a reservoir article is consumed."""
    t = (topic or 'General').capitalize()
    return {
        # Day 0 (Customer-Journey Fix Wave, Finding 4): the offer is
        # a 3-day trial — the subject says so, and it matches the
        # activation path's subject word for word so the
        # already-sent pre-check sees either path's send.
        0: f"Your 3-Day Silvius Trial ({t})",
        1: f"Day 1: {t} Intelligence Briefing",
        2: f"Day 2: {t} — Actionable Signals",
        3: f"⚠️ Day 3: Your {t} Trial Ends Tonight",
    }.get(day, f"Your 3-Day Silvius Trial ({t})")


def _trial_precheck(email: str, day: int, topic: str):
    """Returns (allowed, reason). Fail-closed on lookup error: the
    safety net re-fires tomorrow; a wrong send cannot be unsent."""
    try:
        import send_integrity as _si
        from db import get_connection as _gc
        conn = _gc()
        try:
            _si.ensure_schema(conn)
            row = conn.execute(
                "SELECT status FROM subscribers WHERE email = ?",
                (email,)).fetchone()
            if row and str(row[0] or '').strip().lower() in (
                    'cancelled', 'unsubscribed'):
                return False, f"suppressed_status:{row[0]}"
            if _si.is_suppressed(conn, email):
                return False, 'suppressed_list'
            if _si.trial_day_already_sent(
                    conn, email, _trial_subject_for(day, topic)):
                return False, 'already_sent'
            return True, ''
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"Trial precheck failed for {email}: {e}")
        return False, 'precheck_error'


def _trial_ledger_write(email: str, subject: str, content: str,
                        article_id=None) -> bool:
    """Write the per-send ledger row for a proven drip send
    (send_integrity.write_trial_ledger — rich or simple shape)."""
    try:
        import send_integrity as _si
        from db import get_connection as _gc
        conn = _gc()
        try:
            return _si.write_trial_ledger(conn, email, subject, content,
                                          article_id=article_id)
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"Trial ledger write failed for {email}: {e}")
        return False

# Lazy initialization
_redis_client = None
_celery_app = None
_tasks_registered = False


def _get_redis_client():
    global _redis_client
    if _redis_client is None:
        try:
            import redis
            _redis_client = redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
            _redis_client.ping()
        except Exception as e:
            logger.warning(f"Redis connection failed, Celery features disabled: {e}")
            _redis_client = False
    return _redis_client


def _get_celery_app():
    global _celery_app
    if _celery_app is None:
        try:
            _celery_app = Celery("empire_agents", broker=REDIS_URL, backend=REDIS_URL)
            _celery_app.connection().ensure_connection(max_retries=1)
        except Exception as e:
            logger.warning(f"Celery broker connection failed, Celery features disabled: {e}")
            _celery_app = False
    return _celery_app


def _register_tasks():
    """Register Celery tasks - called lazily when first needed."""
    global _tasks_registered
    if _tasks_registered:
        return
    _tasks_registered = True

    celery = _get_celery_app()
    if not celery:
        return

    from app import seed_reservoir_if_empty, fetch_one, execute_sql, delivery_agent_send

    # ============================================================
    # Agent Tasks
    # ============================================================

    @celery.task(bind=True)
    def scout_agent_task(self, target_vertical: str, geo: str, limit: int = 10):
        """Scout task: discover leads and enqueue enrichment tasks."""
        try:
            from lead_discovery import discover_leads
            leads = discover_leads(vertical=target_vertical, geo=geo) or []
            leads = leads[:limit]
            for lead in leads:
                enrich_agent_task.delay(lead)
            return {"found": len(leads)}
        except Exception as exc:
            raise self.retry(exc=exc, countdown=60, max_retries=3)

    @celery.task(bind=True)
    def enrich_agent_task(self, lead: dict):
        """Enrich and score leads. High-score leads forwarded to sales task."""
        try:
            from lead_discovery import calculate_lead_score
            score = calculate_lead_score(lead)
            lead.setdefault("score", score)
            if score >= int(os.environ.get("LEAD_SCORE_THRESHOLD", "70")):
                sales_agent_task.delay(lead, score)
            return {"enriched": True, "score": score}
        except Exception as exc:
            raise self.retry(exc=exc, countdown=30, max_retries=2)

    @celery.task(bind=True)
    def sales_agent_task(self, lead: dict, score: float):
        """Sales/closer task: generate personalized pitch and send via Resend."""
        if not can_execute("sales"):
            return {"status": "blocked_by_safety"}

        html = f"<p>Hi {lead.get('name','there')}, here is a tailored brief for you.</p>"
        resend_api = os.environ.get("RESEND_API_KEY")
        if not resend_api:
            return {"sent": False, "reason": "no_resend_key"}

        import requests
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
            if ok:
                client = _get_redis_client()
                if client:
                    client.incr("daily_count", 1)
            return {"sent": ok, "status_code": r.status_code, "text": (r.text or '')[:200]}
        except Exception as e:
            return {"sent": False, "error": str(e)}

    # ============================================================
    # Content & Delivery Tasks
    # ============================================================

    @celery.task(bind=True)
    def seed_content_task(self, topic: str = "General Market Radar"):
        """Populate the content reservoir for a topic using the main app helpers."""
        try:
            seed_reservoir_if_empty(topic)
            row = fetch_one(
                "SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0",
                (topic,),
            )
            count = int(row[0]) if row else 0
            return {"ok": True, "topic": topic, "unused_articles": count}
        except Exception as exc:
            raise self.retry(exc=exc, countdown=60, max_retries=2)

    @celery.task(bind=True)
    def deliver_issue_task(self, target_email: str, topic: str = "General Market Radar"):
        """Send the next available issue to a subscriber using the shared delivery helper."""
        try:
            seed_reservoir_if_empty(topic)
            # CC-6/CC-7: newest-first, age-capped claim; invented
            # excluded when the recipient is on a paid plan.
            from app import execute_sql as _exec_sql
            import reservoir_policy as _rp
            _sub = fetch_one(
                "SELECT plan, tier FROM subscribers WHERE email = ?",
                (target_email,)) or {}
            _paid = _rp.paid_tier_for_plan(
                _sub.get('tier') or _sub.get('plan')) if hasattr(_sub, 'get') else False
            row = _rp.claim_one(
                lambda sql, params: _exec_sql(sql, params),
                topic, paid_tier=_paid)
            if not row:
                return {"ok": False, "reason": "tank_empty_or_no_claimable_stock", "topic": topic}

            article_id = int(row.get('id'))
            html = row.get('finished_newsletter') or "<p>Your briefing is ready.</p>"
            execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
            sent = delivery_agent_send(target_email, f"Silvius Issue #{article_id}", html)
            if not sent:
                # L-12 (Fix Wave 2): claim-before-send must not BURN
                # the article on a failed or suppression-refused
                # send — release the claim so the piece stays
                # claimable for a later, successful send.
                try:
                    execute_sql("UPDATE content_reservoir SET is_used = 0 WHERE id = ?", (article_id,), commit=True)
                except Exception:
                    pass
            if sent:
                # T360-2 (Desk D): the canonical write — converges the
                # subscriber_issues schema first and NEVER raises, so a
                # bookkeeping failure can no longer make celery retry
                # a proven send (the duplicate-send vector).
                try:
                    import customer_truth as _ct
                    from db import get_connection as _gc
                    _c = _gc()
                    try:
                        _ct.record_subscriber_issue(
                            _c, target_email, article_id=article_id,
                            subject=f"Silvius Issue #{article_id}",
                            content=html)
                    finally:
                        _c.close()
                except Exception:
                    pass
            return {"ok": bool(sent), "topic": topic, "article_id": article_id, "target_email": target_email}
        except Exception as exc:
            raise self.retry(exc=exc, countdown=45, max_retries=2)

    # ============================================================
    # A++ TRIAL DRIP SEQUENCE — Celery Tasks
    # ============================================================

    def _render_trial_template(day: int, topic: str, email: str, trial_expires_at: str = None):
        """Render day-specific trial email. Returns (subject, html_body)."""
        from app import (
            CURRENT_ENGINE_VERSION, FORENSIC_AUDIT_STAMP, _sign_token,
            render_template, datetime
        )

        day_config = {
            0: {
                "subject": f"Your 3-Day Silvius Trial ({topic.capitalize()})",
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

        # Get article content — CC-6 claim rules (trial path: not a
        # paid tier, but the news age cap still applies).
        # Language-hard (Customer-Journey Fix Wave, Finding 7;
        # Fix 3A, 2026-12-11): the drip letter comes from the
        # subscriber's own maze language or not at all.
        seed_reservoir_if_empty(topic)
        from app import execute_sql as _exec_sql
        import reservoir_policy as _rp
        _drip_lang = 'en'
        try:
            import customer_surface as _cs_drip
            _lrows = _exec_sql(
                "SELECT language FROM subscribers WHERE email = ?",
                (email,))
            if _lrows:
                _drip_lang = _cs_drip.normalize_language(
                    _lrows[0].get('language'))
        except Exception:
            pass
        row = _rp.claim_one(
            lambda sql, params: _exec_sql(sql, params),
            topic, paid_tier=False, language=_drip_lang)
        # Fix 3A (2026-12-11): no any-language fallback — the same
        # language law as the app.py welcome and drip copies. No
        # in-language claim (the claim already reads the topic's
        # shelf aliases) -> the no-content outcome below, never an
        # English letter served as the customer's own.
        if not row:
            return cfg["subject"], f"<p>Trial content for {topic} is being prepared. Check back shortly.</p>", None

        article_id = int(row.get('id'))
        content_html = row.get('finished_newsletter') or "<p>Your briefing is ready.</p>"
        execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)

        # Inject placeholders
        final_body = (content_html
            .replace('{{ article_id }}', str(article_id))
            .replace('{{ engine_version }}', '')
            .replace('{{ audit_stamp }}', '')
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
                issue_date=datetime.datetime.now().strftime('%B %d, %Y'),
                trial_expires_at=trial_expires_at,
                day_number=day,
            )
        except Exception:
            html_body = final_body

        # L-12: the claimed article id rides back with the render so
        # the sender can RELEASE the claim when the send fails or is
        # refused — a burned claim on an unsent piece is lost stock.
        return cfg["subject"], html_body, article_id

    @celery.task(bind=True, max_retries=3, default_retry_delay=300)
    def send_trial_day_email(self, email: str, topic: str, day: int, trial_expires_at: str = None):
        """Send a specific day's trial email (0=welcome, 1,2,3=drip)."""
        if not can_execute("delivery"):
            raise self.retry(exc=Exception("SAFETY_HALT: delivery circuit open"), countdown=60)

        # A-2 pre-checks (2026-12-10): subscriber status + suppression
        # list + the per-send ledger, BEFORE rendering — a suppressed
        # or already-served day consumes no reservoir article and sends
        # nothing. (The choke point in delivery_agent_send would refuse
        # a suppressed send anyway; this keeps the drip from burning an
        # article to learn that, and the ledger check is what stops the
        # three enqueuers double-firing a day.)
        _allowed, _reason = _trial_precheck(email, day, topic)
        if not _allowed:
            try:
                execute_sql(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
                    (f"send_trial_day_{day}", f"Skipped day {day} trial email to {email}: {_reason}"), commit=True
                )
            except Exception:
                pass
            return {"ok": False, "skipped": _reason, "day": day,
                    "email": email, "topic": topic}

        try:
            subject, html_body, _claimed_article_id = _render_trial_template(day, topic, email, trial_expires_at)
            sent = delivery_agent_send(email, subject, html_body)
            if not sent and _claimed_article_id:
                # L-12: release the claim the render burned — the
                # send failed or was refused, the article was never
                # served and must stay claimable.
                try:
                    execute_sql("UPDATE content_reservoir SET is_used = 0 WHERE id = ?", (_claimed_article_id,), commit=True)
                except Exception:
                    pass

            # A-2 ledger write (2026-12-10): a proven drip send lands in
            # subscriber_issues in the same shape the beat writes, so
            # the safety net's MAX(issue_number) guard reads truth.
            if sent:
                _trial_ledger_write(email, subject, html_body)

            # Audit log
            execute_sql(
                "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
                (f"send_trial_day_{day}", f"Sent day {day} trial email to {email}"), commit=True
            )

            # Track daily count for quota
            if sent:
                client = _get_redis_client()
                if client:
                    client.incr("daily_count", 1)

            return {"ok": bool(sent), "day": day, "email": email, "topic": topic}
        except Exception as exc:
            logger = __import__('logging').getLogger('silvius.celery')
            logger.warning(f"Trial day {day} email failed for {email}: {exc}")
            raise self.retry(exc=exc, countdown=300, max_retries=3)

    @celery.task(bind=True, max_retries=2, default_retry_delay=60)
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
            execute_sql(
                "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
                ("schedule_trial_sequence", f"Scheduled 4-email trial sequence for {email} ({topic})"), commit=True
            )

            return {"ok": True, "email": email, "topic": topic, "sequence": [0, 1, 2, 3]}
        except Exception as exc:
            raise self.retry(exc=exc, countdown=60, max_retries=2)

    @celery.task(bind=True, max_retries=2, default_retry_delay=300)
    def check_trial_expiries(self):
        """Daily task (08:00 UTC) — find trials expiring tomorrow and send final reminder."""
        try:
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
                execute_sql(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'TrialDripAgent', ?, 'celery', ?)",
                    ("check_trial_expiries", f"Sent {count} trial expiry reminders"), commit=True
                )

            return {"ok": True, "expiring_tomorrow": count}
        except Exception as exc:
            raise self.retry(exc=exc, countdown=300, max_retries=2)

    # Store references on module for external access
    globals().update({
        'scout_agent_task': scout_agent_task,
        'enrich_agent_task': enrich_agent_task,
        'sales_agent_task': sales_agent_task,
        'seed_content_task': seed_content_task,
        'deliver_issue_task': deliver_issue_task,
        'send_trial_day_email': send_trial_day_email,
        'schedule_trial_sequence': schedule_trial_sequence,
        'check_trial_expiries': check_trial_expiries,
    })


def _load_app_helpers():
    from app import seed_reservoir_if_empty, fetch_one, execute_sql, delivery_agent_send
    return seed_reservoir_if_empty, fetch_one, execute_sql, delivery_agent_send


# Safety defaults (can be overridden by setting Redis keys or env vars)
DEFAULT_RATE_PER_MIN = int(os.environ.get("AGENT_RATE_PER_MIN", "100"))
DEFAULT_DAILY_QUOTA = int(os.environ.get("AGENT_DAILY_QUOTA", "0"))  # 0 = unlimited


def _circuit_ok():
    """Master circuit breaker stored in Redis as key `circuit_breaker` (0 = off)."""
    client = _get_redis_client()
    if not client:
        return True  # Allow if Redis not available
    try:
        val = client.get("circuit_breaker")
        if val is None:
            return True
        return val != b"0"
    except Exception:
        return True


def can_execute(agent_type: str) -> bool:
    if not _circuit_ok():
        return False

    client = _get_redis_client()
    if not client:
        return True  # Allow if Redis not available

    try:
        # daily quota
        daily_quota = int(client.get("daily_quota") or DEFAULT_DAILY_QUOTA)
        if daily_quota > 0:
            today_count = int(client.get("daily_count") or 0)
            if today_count >= daily_quota:
                return False

        # per-agent rate limit (simple sliding window: incr with 60s TTL)
        rate_key = f"rate:{agent_type}"
        rate_limit = int(client.get("rate_per_min") or DEFAULT_RATE_PER_MIN)
        cur = client.incr(rate_key, 1)
        if cur == 1:
            client.expire(rate_key, 60)
        if cur > rate_limit:
            return False
    except Exception:
        return True  # Allow on Redis errors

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
    elif task_name.startswith("celery_app.send_trial_day_email"):
        agent_type = "delivery"
    else:
        agent_type = "generic"

    if not can_execute(agent_type):
        raise Exception("SAFETY_HALT: circuit open or quota/rate-limited")


# Expose lazy getters for external modules that need to queue tasks
def _get_task(name):
    """Get a task by name, registering tasks first if needed."""
    _register_tasks()
    celery = _get_celery_app()
    if not celery:
        return None
    return getattr(celery.tasks, name, None)


# For backward compatibility - these will be None until tasks are registered
scout_agent_task = None
enrich_agent_task = None
sales_agent_task = None
seed_content_task = None
deliver_issue_task = None
send_trial_day_email = None
schedule_trial_sequence = None
check_trial_expiries = None