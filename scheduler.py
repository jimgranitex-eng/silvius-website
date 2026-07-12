"""
APScheduler subsystem for automated delivery and reservoir management.
Jobs:
  - reservoir_refill: Every 6 hours, check and refill content reservoir
  - daily_delivery: Every day at 09:00 UTC, send newsletters to subscribers
"""
import datetime
import logging
import threading
from typing import Optional

logger = logging.getLogger('silvius.scheduler')

_scheduler = None
_HAS_SCHEDULER = False

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.interval import IntervalTrigger
    from apscheduler.triggers.cron import CronTrigger
    _HAS_SCHEDULER = True
except Exception:
    BackgroundScheduler = None
    IntervalTrigger = None
    CronTrigger = None


def init_scheduler(app_context_fn, seed_fn, get_setting_fn, set_setting_fn,
                   scalar_fn, fetch_one_fn, execute_sql_fn, sign_token_fn,
                   render_template_fn, delivery_send_fn):
    """Initialize and start the APScheduler with default jobs.

    Args:
        app_context_fn: Function returning Flask app context
        seed_fn: Function to seed reservoir (topic) -> bool
        get_setting_fn: Function to get app setting (key, default) -> str
        set_setting_fn: Function to set app setting (key, value) -> bool
        scalar_fn: Function to execute scalar SQL
        fetch_one_fn: Function to fetch one row
        execute_sql_fn: Function to execute SQL
        sign_token_fn: Function to sign HMAC token
        render_template_fn: Function to render Jinja template
        delivery_send_fn: Function to send email
    """
    global _scheduler
    if not _HAS_SCHEDULER:
        logger.warning("[SCHEDULER] APScheduler not available — scheduling disabled")
        return None
    if _scheduler is not None:
        return _scheduler

    def _refill():
        _scheduled_reservoir_refill(seed_fn, get_setting_fn, scalar_fn, execute_sql_fn)

    def _deliver():
        _scheduled_daily_delivery(seed_fn, get_setting_fn, scalar_fn, fetch_one_fn,
                                  execute_sql_fn, sign_token_fn, render_template_fn,
                                  delivery_send_fn, app_context_fn)

    try:
        _scheduler = BackgroundScheduler(daemon=True)
        _scheduler.add_job(
            _refill,
            trigger=IntervalTrigger(hours=6),
            id='reservoir_refill',
            name='Reservoir Auto-Refill (6h)',
            replace_existing=True
        )
        _scheduler.add_job(
            _deliver,
            trigger=CronTrigger(hour=9, minute=0),
            id='daily_delivery',
            name='Daily Newsletter Delivery (09:00 UTC)',
            replace_existing=True
        )
        _scheduler.start()
        set_setting_fn('scheduler_enabled', '1')
        set_setting_fn('scheduler_started_at', datetime.datetime.utcnow().isoformat())
        logger.info("[SCHEDULER] APScheduler started — 2 jobs registered")
        return _scheduler
    except Exception as e:
        logger.error("[SCHEDULER] Failed to start scheduler: %s", e)
        _scheduler = None
        return None


def _scheduled_reservoir_refill(seed_fn, get_setting_fn, scalar_fn, execute_sql_fn):
    """Refill reservoir for all topics if inventory is low."""
    try:
        if get_setting_fn('system_killed') == '1':
            logger.info("[SCHEDULER] Reservoir refill skipped: Kill switch active")
            return
        if get_setting_fn('scheduler_enabled', '1') != '1':
            logger.info("[SCHEDULER] Reservoir refill skipped: Scheduler disabled")
            return
        topics = ['General', 'Tech', 'Health', 'Finance']
        refilled = 0
        for topic in topics:
            try:
                unused = scalar_fn("SELECT COUNT(1) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0
                if unused < 3:
                    seeded = seed_fn(topic)
                    if seeded:
                        refilled += 1
            except Exception as e:
                logger.warning("[SCHEDULER] Reservoir refill failed for '%s': %s", topic, e)
        if refilled > 0:
            logger.info("[SCHEDULER] Reservoir refill complete: %d topics refreshed", refilled)
            try:
                execute_sql_fn(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'SchedulerAgent', ?, 'apscheduler', 'auto_refill')",
                    (f"Auto-refilled {refilled} reservoir topics",), commit=True
                )
            except Exception:
                pass
    except Exception as e:
        logger.error("[SCHEDULER] Reservoir refill job failed: %s", e)


def _scheduled_daily_delivery(seed_fn, get_setting_fn, scalar_fn, fetch_one_fn,
                               execute_sql_fn, sign_token_fn, render_template_fn,
                               delivery_send_fn, app_context_fn):
    """Send newsletters to subscribers who haven't received one today."""
    try:
        if get_setting_fn('system_killed') == '1':
            logger.info("[SCHEDULER] Daily delivery skipped: Kill switch active")
            return
        if get_setting_fn('scheduler_enabled', '1') != '1':
            logger.info("[SCHEDULER] Daily delivery skipped: Scheduler disabled")
            return
        if get_setting_fn('division_active_delivery', '1') == '0':
            logger.info("[SCHEDULER] Daily delivery skipped: Delivery division inactive")
            return

        try:
            subs = execute_sql_fn(
                "SELECT email, topic_preference, plan, preferred_delivery_time FROM subscribers WHERE status != 'cancelled' AND (last_newsletter_sent_at IS NULL OR date(last_newsletter_sent_at) < date('now')) LIMIT 100"
            ) or []
        except Exception:
            subs = []

        sent_count = 0
        for sub in subs:
            try:
                email = sub['email']
                topic = sub['topic_preference'] or 'General'
                plan = sub['plan'] or 'trial'

                row = fetch_one_fn(
                    "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
                    (topic,)
                )
                if not row:
                    seed_fn(topic)
                    row = fetch_one_fn(
                        "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
                        (topic,)
                    )

                if not row:
                    continue

                article_id = row.get('id')
                content_html = row.get('finished_newsletter')

                if article_id and content_html:
                    execute_sql_fn("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
                    from app import CURRENT_ENGINE_VERSION, FORENSIC_AUDIT_STAMP
                    final_body = (content_html
                        .replace('{{ article_id }}', str(article_id))
                        .replace('{{ engine_version }}', CURRENT_ENGINE_VERSION)
                        .replace('{{ audit_stamp }}', FORENSIC_AUDIT_STAMP)
                        .replace('{{ issue_date }}', datetime.datetime.now().strftime('%B %d, %Y'))
                        .replace('[[ARTICLE_ID]]', str(article_id))
                    )
                    execute_sql_fn(
                        "UPDATE subscribers SET last_newsletter_sent_at = CURRENT_TIMESTAMP WHERE email = ?",
                        (email,), commit=True
                    )
                    try:
                        token = sign_token_fn(email, str(article_id))
                    except Exception:
                        token = ''

                    try:
                        with app_context_fn():
                            html_body = render_template_fn(
                                'newsletter_premium.html',
                                topic=topic, user_email=email, main_content=final_body,
                                token=token, plan='trial' if 'trial' in str(plan).lower() else 'premium',
                                article_id=article_id,
                            )
                    except Exception:
                        html_body = final_body

                    ok = delivery_send_fn(email, f"Silvius Intel: {topic.capitalize()}", html_body)
                    if ok:
                        sent_count += 1
            except Exception as e:
                logger.warning("[SCHEDULER] Delivery failed: %s", e)

        if sent_count > 0:
            logger.info("[SCHEDULER] Daily delivery complete: %d newsletters sent", sent_count)
    except Exception as e:
        logger.error("[SCHEDULER] Daily delivery job failed: %s", e)


def get_scheduler():
    """Return the current scheduler instance (or None)."""
    return _scheduler


def scheduler_available() -> bool:
    """Return True if APScheduler is available."""
    return _HAS_SCHEDULER
