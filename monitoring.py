"""
monitoring.py — Read-only biz ops monitor (no newsletter writes).

Polls DB + /api/health read-only. Never touches content_reservoir inserts,
delivery sends, or scheduler writes except alert audit rows.
Designed to be safe to run even when newsletter pipeline is frozen.

Usage:
  from monitoring import run_health_snapshot, maybe_alert
  snap = run_health_snapshot()  # dict with grades
  maybe_alert(snap, email_fn)   # sends email only if threshold breached

Env:
  ALERT_EMAIL_TO (who gets alerts), ALERT_ON_TANK_EMPTY=1, ALERT_ON_DELIVERY_FAIL=1
"""
import datetime
import logging
import os

logger = logging.getLogger('silvius.monitoring')

# Thresholds — tune via env
TANK_WARN_UNUSED = int(os.environ.get('TANK_WARN_UNUSED', '3'))
TANK_CRIT_UNUSED = int(os.environ.get('TANK_CRIT_UNUSED', '1'))
DELIVERY_FAIL_WINDOW_H = int(os.environ.get('DELIVERY_FAIL_WINDOW_H', '24'))

def _scalar(query, params=()):
    try:
        from db import scalar
        return scalar(query, params)
    except Exception:
        try:
            import app as _app
            return _app.scalar(query, params)
        except Exception as e:
            logger.debug(f"monitoring scalar failed: {e}")
            return None

def _execute(query, params=()):
    try:
        from db import execute_sql
        return execute_sql(query, params)
    except Exception:
        try:
            import app as _app
            return _app.execute_sql(query, params)
        except Exception as e:
            logger.debug(f"monitoring execute failed: {e}")
            return None

def run_health_snapshot():
    """Read-only snapshot — safe to call from anywhere. No writes."""
    snap = {
        'at': datetime.datetime.utcnow().isoformat() + 'Z',
        'tank': {},
        'subscribers': {},
        'delivery': {},
        'infra': {},
        'grades': {},
    }
    # Tank
    try:
        total = _scalar('SELECT COUNT(1) FROM content_reservoir') or 0
        unused = _scalar('SELECT COUNT(1) FROM content_reservoir WHERE COALESCE(is_used,0)=0') or 0
        by_topic = _execute('SELECT niche_topic as topic, COUNT(1) as total, SUM(CASE WHEN COALESCE(is_used,0)=0 THEN 1 ELSE 0 END) as unused FROM content_reservoir GROUP BY niche_topic') or []
        snap['tank'] = {
            'total': int(total),
            'unused': int(unused),
            'by_topic': [{k: r[k] for k in r.keys()} if hasattr(r, 'keys') else dict(r) for r in by_topic[:20]],
        }
        if unused <= TANK_CRIT_UNUSED:
            snap['grades']['tank'] = 'F'
        elif unused <= TANK_WARN_UNUSED:
            snap['grades']['tank'] = 'C'
        elif unused >= 10:
            snap['grades']['tank'] = 'A'
        else:
            snap['grades']['tank'] = 'B'
    except Exception as e:
        snap['tank']['error'] = str(e)[:200]
        snap['grades']['tank'] = 'E'

    # Subscribers
    try:
        total_subs = _scalar('SELECT COUNT(1) FROM subscribers') or 0
        trial_subs = _scalar("SELECT COUNT(1) FROM subscribers WHERE status='trial'") or 0
        snap['subscribers'] = {'total': int(total_subs), 'trial': int(trial_subs)}
    except Exception as e:
        snap['subscribers']['error'] = str(e)[:200]

    # Delivery last 24h
    try:
        sent_24 = _scalar("SELECT COUNT(1) FROM delivery_logs WHERE status='sent' AND created_at >= datetime('now','-1 day')") or 0
        failed_24 = _scalar("SELECT COUNT(1) FROM delivery_logs WHERE status='failed' AND created_at >= datetime('now','-1 day')") or 0
        # Held sends (Fire-Drill fix, 2026-12-10): rows parked in
        # 'pending' by the send path's outage hold. A blocked provider
        # produces NO 'failed' rows — without this leg the outage is
        # invisible to the alert. A pending row older than ~15
        # minutes inside the last 24h is a held send, not a send in
        # flight.
        held_24 = _scalar("SELECT COUNT(1) FROM delivery_logs WHERE status='pending' AND created_at >= datetime('now','-1 day') AND created_at < datetime('now','-15 minutes')") or 0
        pending_today = _scalar("SELECT COUNT(1) FROM subscribers WHERE status!='cancelled' AND (last_newsletter_sent_at IS NULL OR date(last_newsletter_sent_at) < date('now'))") or 0
        snap['delivery'] = {'sent_24h': int(sent_24), 'failed_24h': int(failed_24), 'held_24h': int(held_24), 'pending_today': int(pending_today)}
        snap['grades']['delivery'] = 'A' if failed_24 == 0 else ('C' if failed_24 < 5 else 'F')
    except Exception as e:
        snap['delivery']['error'] = str(e)[:200]
        snap['grades']['delivery'] = 'E'

    # Infra
    try:
        from app import HAS_SCHEDULER, HAS_RESEND, HAS_GENAI, get_app_setting
        snap['infra'] = {
            'scheduler': bool(HAS_SCHEDULER),
            'resend': bool(HAS_RESEND),
            'genai': bool(HAS_GENAI),
            'killed': get_app_setting('system_killed', '0') == '1',
        }
    except Exception as e:
        snap['infra']['error'] = str(e)[:200]

    # Overall
    grades = [v for v in snap['grades'].values() if v in 'ABCDF']
    order = {'A': 4, 'B': 3, 'C': 2, 'D': 1, 'F': 0, 'E': 0}
    if grades:
        avg = sum(order.get(g, 0) for g in grades) / len(grades)
        snap['grades']['overall'] = 'A' if avg >= 3.5 else 'B' if avg >= 2.5 else 'C' if avg >= 1.5 else 'D' if avg >= 0.5 else 'F'
    else:
        snap['grades']['overall'] = 'C'
    return snap

def should_alert(snap):
    """Decide if alert needed — returns (bool, reason)."""
    reasons = []
    if snap.get('grades', {}).get('tank') in ('F', 'E'):
        reasons.append(f"Tank crit: unused={snap.get('tank',{}).get('unused')} (warn<{TANK_WARN_UNUSED})")
    if snap.get('delivery', {}).get('failed_24h', 0) > 0:
        reasons.append(f"Delivery fails 24h: {snap['delivery']['failed_24h']}")
    if snap.get('delivery', {}).get('held_24h', 0) > 0:
        reasons.append(f"Held sends 24h: {snap['delivery']['held_24h']} (delivery_logs stuck 'pending' — provider outage hold)")
    if snap.get('delivery', {}).get('pending_today', 0) > 50 and snap.get('tank',{}).get('unused', 99) < 2:
        reasons.append(f"Pending {snap['delivery']['pending_today']} but tank {snap['tank']['unused']} — will skip")
    if snap.get('infra', {}).get('killed'):
        reasons.append("Kill switch ACTIVE")
    return (len(reasons) > 0, "; ".join(reasons))

def maybe_alert(snap=None, send_fn=None):
    """If should_alert, call send_fn(subject, html) or log. Never raises."""
    try:
        snap = snap or run_health_snapshot()
        need, reason = should_alert(snap)
        if not need:
            logger.info(f"[MONITOR] OK overall={snap['grades'].get('overall')} tank={snap['grades'].get('tank')} delivery={snap['grades'].get('delivery')}")
            return False
        subject = f"Silvius ALERT: {reason[:80]}"
        body = f"<pre>{__import__('json').dumps(snap, indent=2)[:8000]}</pre><p>Reason: {reason}</p>"
        if send_fn:
            try:
                send_fn(subject, body)
            except Exception as e:
                logger.warning(f"monitor send_fn failed: {e}")
        logger.warning(f"[MONITOR] ALERT: {reason}")
        # Audit row (read-only safe — agent_audit, not reservoir)
        try:
            _execute("INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'MonitorAgent', ?, 'monitor', ?)", (f"ALERT: {reason[:100]}", f"snapshot grade {snap['grades'].get('overall')}"), )
            # use execute_sql with commit via db
            from db import execute_sql as _ex
            _ex("INSERT INTO agent_audit (timestamp, agent, task, source, reason) VALUES (CURRENT_TIMESTAMP, 'MonitorAgent', ?, 'monitor', ?)", (f"ALERT: {reason[:100]}", f"snapshot grade {snap['grades'].get('overall')}"), commit=True)
        except Exception:
            pass
        return True
    except Exception as e:
        logger.debug(f"maybe_alert failed: {e}")
        return False
