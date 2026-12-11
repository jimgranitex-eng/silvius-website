"""
APScheduler subsystem for automated delivery and reservoir management — A++.
Jobs:
  - reservoir_refill: Every 6 hours, topic-aware refill (all customer topics + defaults)
  - windowed_delivery: Every 15 minutes, sends to subscribers whose preferred_delivery_time falls in current window (idempotent, holiday-aware, health-tracked)
  - trial_expiry_check: Daily 08:00 UTC via Celery or sync fallback
  - trial_drip_safety_net: Daily 09:30 UTC catches missed Day 1/2/3
  - support_housekeeping: Every 2 hours, auto-close/escalate tickets
A++ guarantees: misfire_grace_time, coalesce/max_instances, health telemetry in app_settings, dedup sentinel, dynamic topic discovery.
"""
import datetime
import logging
import os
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

# A++: canonical topic list (union with DB-discovered topics at runtime)
_CANONICAL_TOPICS = ['General', 'Lifestyle', 'Home Renovation', 'Kitchen', 'Fashion', 'Travel', 'Food', 'Productivity', 'Tech', 'Health', 'Finance']

def _is_holiday_today() -> bool:
    today = datetime.date.today()
    return (today.month == 11 and 24 <= today.day <= 30) or (today.month == 12) or (today.month == 1 and today.day <= 5)

def _parse_hhmm(s: str):
    try:
        parts = str(s or '09:00').strip().split(':')
        h = max(0, min(23, int(parts[0])))
        m = max(0, min(59, int(parts[1]) if len(parts) > 1 else 0))
        return h, m
    except Exception:
        return 9, 0

def _should_deliver_now(preferred: str, now: datetime.datetime, window_min: int = 15) -> bool:
    """True if preferred time falls within [now - window, now] (UTC). Handles wrap."""
    ph, pm = _parse_hhmm(preferred)
    # Convert preferred to minutes since midnight
    pref_min = ph * 60 + pm
    now_min = now.hour * 60 + now.minute
    # Delivery window: now_min - window_min <= pref_min <= now_min  (allows catch-up if job was late)
    # For exact windowed 15-min cadence, we check pref_min in (now_min - window_min, now_min]
    # Also handle midnight wrap: e.g. now 00:05, pref 23:55 should NOT fire
    if pref_min <= now_min and pref_min > now_min - window_min:
        return True
    # Also allow exact match for first 15-min after boot when window straddles
    # If preferred is 09:00 and now is 09:14, pref_min=540 now_min=554 => 540>539 true => deliver
    return False

def _book_integrity_gate(set_setting_fn, where):
    """A-4 pre-send book-integrity gate (2026-12-10, mirrors app.py):
    PRAGMA integrity_check on the live book; fail-closed with the
    alarm setting set so the patrol sees why sends are held."""
    try:
        import send_integrity as _si
        from db import get_connection as _gc
        _conn = _gc()
        try:
            ok, detail = _si.book_integrity_ok(_conn)
        finally:
            _conn.close()
    except Exception as e:
        ok, detail = False, f'integrity gate error: {e}'
    if not ok:
        logger.error('[INTEGRITY-GATE] %s: book integrity_check FAILED: %s', where, detail)
        if set_setting_fn:
            try:
                set_setting_fn('scheduler_integrity_alarm',
                               f'{where}: integrity_check failed: {detail}')
                set_setting_fn('scheduler_last_delivery_alarm',
                               f'Book integrity_check failed at {where} — sends held (fail-closed)')
            except Exception:
                pass
    return ok


def _fire_monitoring_alert(set_setting_fn, execute_sql_fn):
    """A-3 (2026-12-10, mirrors app.py): invoke monitoring.maybe_alert
    with the house alert channel as send_fn — the alert lands on the
    monitoring_last_alert_* settings the patrol reads, plus an
    agent_audit row. Never raises."""
    try:
        import monitoring as _mon

        def _send(subject, body):
            if set_setting_fn:
                try:
                    set_setting_fn('monitoring_last_alert_at',
                                   datetime.datetime.utcnow().isoformat())
                    set_setting_fn('monitoring_last_alert_subject',
                                   str(subject)[:200])
                except Exception:
                    pass
            try:
                execute_sql_fn(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'MonitorAgent', ?, 'house-alert', ?)",
                    (str(subject)[:200], str(body)[:500]), commit=True)
            except Exception:
                pass

        return bool(_mon.maybe_alert(send_fn=_send))
    except Exception as e:
        logger.debug('monitoring alert invocation failed: %s', e)
        return False


def init_scheduler(app_context_fn, seed_fn, get_setting_fn, set_setting_fn,
                   scalar_fn, fetch_one_fn, execute_sql_fn, sign_token_fn,
                   render_template_fn, delivery_send_fn):
    """Initialize and start the APScheduler with A++ defaults."""
    global _scheduler
    if not _HAS_SCHEDULER:
        logger.warning("[SCHEDULER] APScheduler not available — scheduling disabled")
        return None
    if _scheduler is not None:
        return _scheduler

    def _refill():
        _scheduled_reservoir_refill(seed_fn, get_setting_fn, scalar_fn, execute_sql_fn, set_setting_fn)

    def _deliver():
        _scheduled_daily_delivery(seed_fn, get_setting_fn, scalar_fn, fetch_one_fn,
                                  execute_sql_fn, sign_token_fn, render_template_fn,
                                  delivery_send_fn, app_context_fn, set_setting_fn)

    def _trial_expiry():
        try:
            from celery_app import _get_task
            t = _get_task('check_trial_expiries')
            if t:
                t.delay()
                logger.info("[SCHEDULER] Trial expiry check via Celery")
                return
        except Exception as e:
            logger.debug(f"[SCHEDULER] Celery expiry unavailable: {e}")
        # sync fallback — imported lazily from app
        try:
            import app as _app
            if hasattr(_app, '_run_trial_expiry_check_sync'):
                _app._run_trial_expiry_check_sync()
        except Exception as e:
            logger.warning(f"[SCHEDULER] Sync expiry fallback failed: {e}")

    def _drip_net():
        try:
            import app as _app
            if hasattr(_app, '_scheduled_trial_drip_safety_net'):
                _app._scheduled_trial_drip_safety_net()
        except Exception as e:
            logger.warning(f"[SCHEDULER] Drip safety net failed: {e}")

    # A-4: the scheduler does not start against a corrupt book.
    if not _book_integrity_gate(set_setting_fn, 'scheduler start (scheduler.py)'):
        return None

    def _support_housekeeping():
        try:
            from db import execute_sql
            execute_sql("UPDATE support_tickets SET status='closed' WHERE status='resolved' AND resolved_at < datetime('now','-7 days')", commit=True)
            # Premium Build-Out (2026-12-10): FRONT-OF-QUEUE SUPPORT —
            # an unanswered Premium subscriber's ticket escalates after
            # 4 hours, not 24 (premium_edition.PREMIUM_SUPPORT_
            # ESCALATE_HOURS); it runs first so the premium reason is
            # the one recorded.
            execute_sql("UPDATE support_tickets SET escalated=1, escalate_reason='auto: premium 4h no reply', priority='high' WHERE status='open' AND escalated=0 AND created_at < datetime('now','-4 hours') AND email IN (SELECT email FROM subscribers WHERE LOWER(TRIM(plan)) = 'premium')", commit=True)
            escalated = execute_sql("UPDATE support_tickets SET escalated=1, escalate_reason='auto: 24h no reply', priority='high' WHERE status='open' AND escalated=0 AND created_at < datetime('now','-1 day')", commit=True)
            if escalated:
                logging.getLogger('silvius.scheduler').info(f"[SUPPORT] Auto-escalated {escalated} stale tickets")
            # health tick
            try:
                set_setting_fn('support_last_housekeeping_at', datetime.datetime.utcnow().isoformat())
            except Exception:
                pass
        except Exception as e:
            logging.getLogger('silvius.scheduler').warning(f"[SUPPORT] housekeeping failed: {e}")

    try:
        _scheduler = BackgroundScheduler(
            daemon=True,
            job_defaults={'coalesce': True, 'max_instances': 1, 'misfire_grace_time': 300}
        )
        _scheduler.add_job(
            _refill, trigger=IntervalTrigger(hours=6),
            id='reservoir_refill', name='Reservoir Auto-Refill (6h, topic-aware)',
            replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=600
        )
        # A++ windowed delivery: every 15 minutes instead of fixed 09:00
        _scheduler.add_job(
            _deliver, trigger=CronTrigger(minute='*/15'),
            id='windowed_delivery', name='Windowed Newsletter Delivery (every 15m, prefers HH:MM)',
            replace_existing=True, coalesce=False, max_instances=1, misfire_grace_time=300
        )
        # Keep legacy daily 09:00 as safety catch-all (idempotent, won't double-send due to date guard)
        _scheduler.add_job(
            _deliver, trigger=CronTrigger(hour=9, minute=0),
            id='daily_delivery_catchall', name='Daily Delivery Catch-all (09:00 UTC)',
            replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=600
        )
        _scheduler.add_job(
            _trial_expiry, trigger=CronTrigger(hour=8, minute=0),
            id='trial_expiry_check', name='Trial Expiry Check (08:00 UTC)',
            replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=600
        )
        _scheduler.add_job(
            _drip_net, trigger=CronTrigger(hour=9, minute=30),
            id='trial_drip_safety_net', name='Trial Drip Safety Net (09:30 UTC)',
            replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=600
        )
        _scheduler.add_job(
            _support_housekeeping, trigger=IntervalTrigger(hours=2),
            id='support_housekeeping', name='Support Auto-Housekeeping (2h)',
            replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=600
        )
        # Sunset rule (Spec S-4; Fix Wave 2, L-9): daily pass,
        # REPORT-FIRST — state transitions apply only when
        # SUNSET_EXECUTE=1 (sunset.execute_enabled). The pass records
        # its stage counts as settings for the patrol surfaces.
        def _sunset_pass():
            try:
                import sunset as _sunset
                import send_integrity as _si_sun
                from db import get_connection as _sun_conn_fn
                _sc = _sun_conn_fn()
                try:
                    _si_sun.ensure_schema(_sc)
                    _res = _sunset.run_sunset(_sc)
                finally:
                    _sc.close()
                try:
                    set_setting_fn('sunset_last_pass_at', datetime.datetime.utcnow().isoformat())
                    set_setting_fn('sunset_last_candidates', str(len(_res['candidates'])))
                    set_setting_fn('sunset_last_due', str(len(_res['due'])))
                    set_setting_fn('sunset_last_transitions', str(_res['transitions']))
                except Exception:
                    pass
            except Exception as e:
                logger.warning(f"[SCHEDULER] Sunset pass failed: {e}")
        _scheduler.add_job(
            _sunset_pass, trigger=CronTrigger(hour=7, minute=30),
            id='sunset_rule', name='Sunset Rule S-4 (07:30 UTC, report-first)',
            replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=600
        )
        _scheduler.start()
        set_setting_fn('scheduler_enabled', '1')
        set_setting_fn('scheduler_started_at', datetime.datetime.utcnow().isoformat())
        set_setting_fn('scheduler_version', 'A++-windowed-15m-v1')
        set_setting_fn('scheduler_last_heartbeat', datetime.datetime.utcnow().isoformat())
        logger.info("[SCHEDULER] APScheduler A++ started — 6 jobs (refill, windowed_delivery, catchall, expiry, drip_net, support)")
        return _scheduler
    except Exception as e:
        logger.error("[SCHEDULER] Failed to start scheduler: %s", e)
        _scheduler = None
        return None


def _scheduled_reservoir_refill(seed_fn, get_setting_fn, scalar_fn, execute_sql_fn, set_setting_fn=None):
    """Refill reservoir for all topics if inventory is low — A++ topic-aware."""
    try:
        if get_setting_fn('system_killed') == '1':
            logger.info("[SCHEDULER] Reservoir refill skipped: Kill switch active")
            return
        if get_setting_fn('scheduler_enabled', '1') != '1':
            logger.info("[SCHEDULER] Reservoir refill skipped: Scheduler disabled")
            return
        # Discover topics from subscribers + canonical list
        topics_set = set(_CANONICAL_TOPICS)
        try:
            rows = execute_sql_fn("SELECT DISTINCT topic_preference FROM subscribers WHERE topic_preference IS NOT NULL AND TRIM(topic_preference) != ''") or []
            for r in rows:
                tp = (r.get('topic_preference') or r[0] if isinstance(r, (list, tuple)) else r.get('topic_preference')) if isinstance(r, dict) else None
                # handle both dict and tuple row shapes
                if isinstance(r, dict):
                    v = r.get('topic_preference')
                else:
                    try:
                        v = r[0]
                    except Exception:
                        v = None
                if v:
                    topics_set.add(str(v).strip())
        except Exception as e:
            logger.debug(f"[SCHEDULER] Topic discovery fallback: {e}")
        topics = sorted(topics_set)
        refilled = 0
        low_topics = []
        for topic in topics:
            try:
                unused = scalar_fn("SELECT COUNT(1) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0
                if unused < 3:
                    low_topics.append(f"{topic}({unused})")
                    seeded = seed_fn(topic)
                    if seeded:
                        refilled += 1
            except Exception as e:
                logger.warning("[SCHEDULER] Reservoir refill failed for '%s': %s", topic, e)
        if set_setting_fn:
            try:
                set_setting_fn('reservoir_last_refill_at', datetime.datetime.utcnow().isoformat())
                set_setting_fn('reservoir_last_refill_count', str(refilled))
                if low_topics:
                    set_setting_fn('reservoir_last_low_topics', ','.join(low_topics)[:500])
            except Exception:
                pass
        if refilled > 0:
            logger.info("[SCHEDULER] Reservoir refill complete: %d topics refreshed [%s]", refilled, ','.join(low_topics))
            try:
                execute_sql_fn(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'SchedulerAgent', ?, 'apscheduler', 'auto_refill')",
                    (f"Auto-refilled {refilled} reservoir topics: {','.join(low_topics)}",), commit=True
                )
            except Exception:
                pass
        else:
            logger.info("[SCHEDULER] Reservoir healthy: no refill needed (checked %d topics)", len(topics))
    except Exception as e:
        logger.error("[SCHEDULER] Reservoir refill job failed: %s", e)
        if set_setting_fn:
            try:
                set_setting_fn('reservoir_last_error', str(e)[:400])
            except Exception:
                pass


def _scheduled_daily_delivery(seed_fn, get_setting_fn, scalar_fn, fetch_one_fn,
                               execute_sql_fn, sign_token_fn, render_template_fn,
                               delivery_send_fn, app_context_fn, set_setting_fn=None):
    """Send newsletters — windowed by preferred_delivery_time, idempotent, holiday-aware."""
    # A-4: no tick sends against a book that fails integrity_check.
    if not _book_integrity_gate(set_setting_fn, 'beat start (scheduler.py)'):
        return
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

        now = datetime.datetime.utcnow()
        # Health tick
        if set_setting_fn:
            try:
                set_setting_fn('scheduler_last_delivery_tick', now.isoformat())
            except Exception:
                pass

        # A++ holiday guard: log but don't hard-block (holiday_free handled in pricing; still deliver for trials)
        is_holiday = _is_holiday_today()
        if is_holiday:
            logger.info("[SCHEDULER] Holiday mode: %s — delivering with holiday_free pricing (no skip)", datetime.date.today().isoformat())

        try:
            # Sync fix B4 (2026-12-08): gate vocabulary matches the webhook's writes —
            # 'cancelled' and 'unsubscribed' are hard stops; 'past_due' is served only
            # inside the grace window (PAST_DUE_GRACE_DAYS, default 7) from past_due_since.
            _grace_days = 7
            try:
                _grace_days = int(os.environ.get('PAST_DUE_GRACE_DAYS', '7') or 7)
            except Exception:
                _grace_days = 7
            subs = execute_sql_fn(
                "SELECT email, topic_preference, plan, preferred_delivery_time, last_newsletter_sent_at, language, preferred_frequency FROM subscribers "
                "WHERE status NOT IN ('cancelled', 'unsubscribed') "
                "AND (status != 'past_due' OR past_due_since IS NULL OR date(past_due_since) >= date('now', '-" + str(_grace_days) + " days')) "
                "AND (trial_expires_at IS NULL OR date(trial_expires_at) >= date('now')) "
                "AND (status NOT IN ('pass', 'pass_expired') OR EXISTS (SELECT 1 FROM passes WHERE passes.subscriber_id = subscribers.id AND passes.status = 'active' AND datetime(passes.expires_at) > datetime('now'))) "
                "AND (last_newsletter_sent_at IS NULL OR date(last_newsletter_sent_at) < date('now')) LIMIT 250"
            ) or []
        except Exception:
            subs = []

        # Phase 5 §1.3 — PLAN CADENCE GATE (the frequency defect): the selection
        # above only knew "not sent today", so every tier was served daily.
        # Cadence of record: Starter weekly · Standard daily · Premium daily.
        # A Starter subscriber whose last send is under 7 days old is NOT due.
        def _cadence_due(s):
            plan = str(s.get('plan') or '').strip().lower()
            if plan != 'starter':
                return True
            last = s.get('last_newsletter_sent_at')
            if not last:
                return True
            try:
                last_dt = datetime.datetime.fromisoformat(str(last).replace('Z', '')[:19])
            except Exception:
                return True
            return (datetime.datetime.utcnow() - last_dt).days >= 7
        subs = [s for s in subs if _cadence_due(s)]

        # Window filter: only subs whose preferred time is within last 15 min
        # Fallback: if job is the 09:00 catchall or window has no matches, deliver catchall subs whose time is 09:00 or has no time
        due_subs = []
        catchall_subs = []
        for s in subs:
            pref = s.get('preferred_delivery_time') or '09:00'
            if _should_deliver_now(pref, now, window_min=15):
                due_subs.append(s)
            elif pref.strip() == '09:00' or not s.get('preferred_delivery_time'):
                catchall_subs.append(s)

        # If windowed run has matches, use them; otherwise if this is the 09:00 catchall minute, use catchall
        if due_subs:
            target_subs = due_subs
            logger.info(f"[SCHEDULER] Windowed delivery tick {now.strftime('%H:%M')} — {len(due_subs)} due / {len(subs)} pending")
        elif now.hour == 9 and now.minute < 15:
            # 09:00 catchall window: deliver catchall subs that haven't been sent
            target_subs = catchall_subs[:100]
            if target_subs:
                logger.info(f"[SCHEDULER] Catch-all 09:00 delivery — {len(target_subs)} subs (no preferred time)")
            else:
                logger.info(f"[SCHEDULER] Windowed tick {now.strftime('%H:%M')} — no subs due (pending {len(subs)})")
                target_subs = []
        else:
            # No one due this 15-min window — heartbeat only
            if set_setting_fn and subs:
                try:
                    set_setting_fn('scheduler_last_window_pending', str(len(subs)))
                except Exception:
                    pass
            # still record heartbeat
            if not subs:
                logger.debug(f"[SCHEDULER] Windowed tick {now.strftime('%H:%M')} — no pending subscribers")
            return

        # Premium Build-Out (2026-12-10): FIRST IN LINE — Premium
        # subscribers are served first in the window (mirror of the
        # operative beat in app.py).
        try:
            import premium_edition as _pe_sort
            target_subs = _pe_sort.sort_targets(target_subs)
        except Exception:
            pass
        sent_count = 0
        skipped_no_content = 0
        failed_count = 0
        _extra_ids = []
        for sub in target_subs:
            try:
                email = sub['email']
                topic = sub['topic_preference'] or 'General'
                plan = sub['plan'] or 'trial'
                _extra_ids = []

                # CC-6/CC-7 (2026-12-10, parallel to app.py's beat):
                # newest-first, age-capped claim; invented excluded
                # for paid tiers; no stale/invented fallback.
                import reservoir_policy as _rp
                def _claim_fetch(sql, params):
                    import sqlite3 as _sqlite3
                    from db import get_connection as _gc
                    _conn = _gc()
                    try:
                        _conn.row_factory = _sqlite3.Row
                        return _conn.execute(sql, params).fetchall()
                    finally:
                        _conn.close()
                _paid_claim = _rp.paid_tier_for_plan(plan)
                # Language-first claim (Customer-Journey Fix Wave,
                # Finding 7): the daily letter comes from the
                # subscriber's own maze language; the any-language
                # claim below is the logged fallback, never silent.
                _sub_lang = 'en'
                try:
                    import customer_surface as _cs_sched
                    _sub_lang = _cs_sched.normalize_language(
                        sub.get('language'))
                except Exception:
                    pass
                row = _rp.claim_one(_claim_fetch, topic,
                                    paid_tier=_paid_claim,
                                    language=_sub_lang)
                if not row:
                    if _sub_lang != 'en':
                        logger.info("[SCHEDULER] no claimable %s stock for %s — any-language claim for %s (language fallback, logged)", _sub_lang, topic, email)
                    seed_fn(topic)
                    row = _rp.claim_one(_claim_fetch, topic, paid_tier=_paid_claim)

                if not row:
                    skipped_no_content += 1
                    continue

                article_id = row.get('id')
                content_html = row.get('finished_newsletter')

                if article_id and content_html:
                    # Idempotent reservoir mark
                    execute_sql_fn("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
                    from app import CURRENT_ENGINE_VERSION, FORENSIC_AUDIT_STAMP
                    final_body = (content_html
                        .replace('{{ article_id }}', str(article_id))
                        .replace('{{ engine_version }}', '')
                        .replace('{{ audit_stamp }}', '')
                        .replace('{{ issue_date }}', datetime.datetime.now().strftime('%B %d, %Y'))
                        .replace('[[ARTICLE_ID]]', str(article_id))
                    )
                    # Premium Build-Out (2026-12-10): THE FULL SHELF
                    # second briefing + SUNDAY DEEP DIVE — mirror of
                    # the operative beat in app.py (same claims, same
                    # paid rules, extras released if the send fails).
                    if str(plan).strip().lower() == 'premium':
                        try:
                            import premium_edition as _pe
                            _claimed = []
                            _xrow = _pe.claim_extra(
                                _claim_fetch, topic, now.date(),
                                paid_tier=True, exclude_ids={article_id})
                            if _xrow:
                                _claimed.append(('wide-shelf', _xrow))
                            if _pe.is_sunday(now.date()):
                                _drow = _pe.claim_deep_dive(
                                    _claim_fetch, topic, paid_tier=True,
                                    exclude_ids={article_id} | {r.get('id') for _, r in _claimed})
                                if _drow:
                                    _claimed.append(('deep-dive', _drow))
                            _extras = []
                            for _kind, _xr in _claimed:
                                _xid = _xr.get('id')
                                _xhtml = _xr.get('finished_newsletter')
                                if not _xid or not _xhtml:
                                    continue
                                execute_sql_fn("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (_xid,), commit=True)
                                _extra_ids.append(_xid)
                                _xbody = (_xhtml
                                    .replace('{{ article_id }}', str(_xid))
                                    .replace('{{ engine_version }}', '')
                                    .replace('{{ audit_stamp }}', '')
                                    .replace('{{ issue_date }}', datetime.datetime.now().strftime('%B %d, %Y'))
                                    .replace('[[ARTICLE_ID]]', str(_xid))
                                )
                                _extras.append({'kind': _kind,
                                                'topic': _xr.get('sector') or topic,
                                                'html': _xbody})
                            if _extras:
                                final_body = _pe.compose_body(final_body, _extras)
                        except Exception as _pe_e:
                            logger.warning("[SCHEDULER] Premium composition failed for %s (lead served alone): %s", email, _pe_e)
                            for _xid in _extra_ids:
                                try:
                                    execute_sql_fn("UPDATE content_reservoir SET is_used = 0 WHERE id = ?", (_xid,), commit=True)
                                except Exception:
                                    pass
                            _extra_ids = []
                    # Assurance Pass 2026-12-10 (Leg 2): the served stamp is
                    # written AFTER a proven send (below), never before. The
                    # old mark-before-send (with its rowcount never checked —
                    # "proceed regardless") stamped the subscriber served
                    # even when the send then failed, silently skipping them
                    # for the day. A failed send now leaves the stamp
                    # untouched so the next tick retries.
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

                    ok = delivery_send_fn(email, f"Silvius: {topic.capitalize()} Briefing", html_body)
                    if not ok:
                        failed_count += 1
                        # Premium Build-Out: a failed send releases
                        # the extras claimed for this letter.
                        for _xid in _extra_ids:
                            try:
                                execute_sql_fn("UPDATE content_reservoir SET is_used = 0 WHERE id = ?", (_xid,), commit=True)
                            except Exception:
                                pass
                    if ok:
                        sent_count += 1
                        # Served stamp — only on a proven send (Leg 2 note
                        # above); the date guard keeps it idempotent.
                        try:
                            execute_sql_fn(
                                "UPDATE subscribers SET last_newsletter_sent_at = CURRENT_TIMESTAMP WHERE email = ? AND (last_newsletter_sent_at IS NULL OR date(last_newsletter_sent_at) < date('now'))",
                                (email,), commit=True
                            )
                        except Exception:
                            pass
                        # Record issue for grade/CRM
                        try:
                            execute_sql_fn(
                                "INSERT INTO subscriber_issues (subscriber_id, issue_number, subject, content, sent_at, status) SELECT id, COALESCE((SELECT MAX(issue_number) FROM subscriber_issues WHERE subscriber_id = subscribers.id),0)+1, ?, ?, CURRENT_TIMESTAMP, 'sent' FROM subscribers WHERE email = ?",
                                (f"Silvius: {topic.capitalize()} Briefing", final_body[:10000], email), commit=True
                            )
                        except Exception:
                            pass
            except Exception as e:
                failed_count += 1
                for _xid in _extra_ids:
                    try:
                        execute_sql_fn("UPDATE content_reservoir SET is_used = 0 WHERE id = ?", (_xid,), commit=True)
                    except Exception:
                        pass
                logger.warning("[SCHEDULER] Delivery failed: %s", e)

        # Health telemetry
        if set_setting_fn:
            try:
                set_setting_fn('scheduler_last_delivery_at', now.isoformat())
                set_setting_fn('scheduler_last_delivery_sent', str(sent_count))
                set_setting_fn('scheduler_last_delivery_skipped', str(skipped_no_content))
                set_setting_fn('scheduler_last_pending', str(len(subs)))
                # Assurance Leg 5/A-3: failed sends surface as the named
                # alarm setting (patrol backup read) AND fire the
                # monitoring alert through the house channel.
                set_setting_fn('scheduler_last_delivery_failed', str(failed_count))
                if failed_count > 0:
                    set_setting_fn('scheduler_last_delivery_alarm',
                                   f"{failed_count} send(s) failed in the {now.strftime('%H:%M')} UTC tick — see delivery_logs status='failed'")
                else:
                    set_setting_fn('scheduler_last_delivery_alarm', '')
            except Exception:
                pass
        if failed_count > 0:
            _fire_monitoring_alert(set_setting_fn, execute_sql_fn)
        if sent_count > 0 or skipped_no_content > 0:
            logger.info("[SCHEDULER] Windowed delivery complete: %d sent, %d skipped(no content), pending %d", sent_count, skipped_no_content, len(subs))
            try:
                execute_sql_fn(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'SchedulerAgent', ?, 'apscheduler', 'windowed_delivery')",
                    (f"Windowed delivery: {sent_count} sent, {skipped_no_content} skipped @ {now.strftime('%H:%M')} UTC",), commit=True
                )
            except Exception:
                pass
    except Exception as e:
        logger.error("[SCHEDULER] Daily delivery job failed: %s", e)
        if set_setting_fn:
            try:
                set_setting_fn('scheduler_last_error', str(e)[:500])
                set_setting_fn('scheduler_last_error_at', datetime.datetime.utcnow().isoformat())
            except Exception:
                pass


def get_scheduler():
    """Return the current scheduler instance (or None)."""
    return _scheduler


def scheduler_available() -> bool:
    """Return True if APScheduler is available."""
    return _HAS_SCHEDULER
