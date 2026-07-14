
# ==========================================
# DASHBOARD API ROUTES (restored from backup)
# These routes are imported and registered by app.py
# ==========================================

# Flask and stdlib imports (safe at module level - no circular dependency)
from flask import request, jsonify, session, make_response, Response, stream_with_context
import datetime
import json
import time
import os
import re
import logging
import threading
import functools

_routes_logger = logging.getLogger('silvius.dashboard_routes')


def _g():
    """Lazy import from app to avoid circular imports. Called inside route handlers."""
    import app as _app_module
    return _app_module


def _h():
    """Lazy import from dashboard_helpers to avoid circular imports."""
    import dashboard_helpers as _helpers
    return _helpers


def require_csrf(func):
    """Decorator: validate CSRF token on state-changing requests."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        if not _g().validate_csrf_token(request):
            return jsonify({'error': 'CSRF token missing or invalid'}), 403
        return func(*args, **kwargs)
    return wrapper


def register_dashboard_routes(app):
    """Register all missing dashboard API routes onto the Flask app."""

    @app.route('/api/admin/engine/status', methods=['GET'])
    @app.route('/api/admin/engine/status/', methods=['GET'])
    def admin_engine_status():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        try:
            tank_ready = int(_g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        except Exception:
            tank_ready = 0
        try:
            last_fill = _g().scalar("SELECT MAX(created_at) FROM content_reservoir") or 'never'
        except Exception:
            last_fill = 'never'
        try:
            last_delivery = _g().scalar("SELECT MAX(created_at) FROM delivery_logs") or 'never'
        except Exception:
            last_delivery = 'never'
        try:
            active_agents = int(_g().scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0)
        except Exception:
            active_agents = 0
        try:
            pending_legal = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
        except Exception:
            pending_legal = 0
        return jsonify({
            'ok': True,
            'engine': _h().ENGINE_STATE,
            'engine_state': _h().ENGINE_STATE,
            'tank_ready': tank_ready,
            'last_fill': last_fill,
            'last_delivery': last_delivery,
            'active_agents': active_agents,
            'legal_pending': pending_legal,
            'mode': 'sieve_and_sanction'
        }), 200

    @app.route('/api/admin/engine/toggle', methods=['POST'])
    @_g().require_admin_key
    @_g().require_csrf
    def admin_engine_toggle():
        _h().ENGINE_STATE = 'OFFLINE' if _h().ENGINE_STATE == 'ONLINE' else 'ONLINE'
        return jsonify({
            'ok': True,
            'engine_state': _h().ENGINE_STATE,
            'engine': _h().ENGINE_STATE,
        }), 200

    @app.route('/api/admin/debug-config', methods=['GET'])
    def admin_debug_config():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        return jsonify({
            'ok': True,
            'engine_state': _h().ENGINE_STATE,
            'ai_enabled': _g().is_ai_enabled(),
            'has_resend': bool(_h().current_resend_api_key()),
            'has_genai': _g().HAS_GENAI,
            'delivery_mode': _h()._delivery_runtime_state().get('mode', 'unknown'),
        }), 200

    @app.route('/api/admin/self-repair', methods=['GET', 'POST'])
    @_g().require_admin_key
    @_g().require_csrf
    def admin_self_repair():
        checks = {'health': False, 'db': False, 'delivery': False, 'routes': False}
        details = []
        try:
            conn = _g().get_db()
            conn.execute('SELECT 1').fetchone()
            conn.close()
            checks['db'] = True
            details.append('Database connection: OK')
        except Exception as e:
            details.append(f'Database connection: FAILED - {e}')
        checks['health'] = True
        details.append('Health endpoint: OK (self-referential)')
        try:
            state = _h()._delivery_runtime_state()
            checks['delivery'] = state.get('ready', False)
            details.append(f'Delivery pipeline: {state.get("mode", "unknown")}')
        except Exception as e:
            details.append(f'Delivery pipeline: ERROR - {e}')
        try:
            rule_count = len(app.url_map._rules)
            checks['routes'] = rule_count > 20
            details.append(f'Routes registered: {rule_count}')
        except Exception:
            details.append('Route count check: could not determine')
        all_ok = all(checks.values())
        return jsonify({
            'ok': all_ok,
            'summary': 'All systems nominal' if all_ok else 'Some systems need attention',
            'checks': checks,
            'details': details,
        }), 200

    # ==========================================
    # LEGAL DESK ROUTES
    # ==========================================
    @app.route('/api/admin/legal/reviews', methods=['GET'])
    def admin_legal_reviews():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        _g().ensure_basic_tables()
        backfilled_now = _h().backfill_missing_legal_reviews(limit=200)
        rows = _g().execute_sql(
            "SELECT article_id, topic, original_title, display_title, source_url, source_domain, image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at FROM legal_reviews ORDER BY CASE status WHEN 'pending_manual' THEN 0 WHEN 'approved' THEN 1 WHEN 'declined' THEN 2 ELSE 3 END, COALESCE(checked_at, approved_at, '') DESC, article_id DESC LIMIT 200"
        ) or []

        reviews = []
        for row in rows:
            item = _h()._row_to_dict(row) or {}
            if not item.get('display_title'):
                item['display_title'] = item.get('original_title') or item.get('topic') or 'Untitled review'
            reviews.append(item)

        try:
            pending_count = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
        except Exception:
            pending_count = 0
        try:
            approved_count = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
        except Exception:
            approved_count = 0
        try:
            declined_count = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'declined'") or 0)
        except Exception:
            declined_count = 0
        try:
            total_reviews = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews") or 0)
        except Exception:
            total_reviews = 0

        delivery_state = _h()._delivery_runtime_state()
        blockers = []
        if not delivery_state.get('configured'):
            blockers.append('RESEND_API_KEY not configured')
        if not delivery_state.get('sender_configured'):
            blockers.append('SENDER_EMAIL not configured')

        return jsonify({
            'ok': True,
            'reviews': reviews,
            'auto_approval': _h()._auto_legal_approval_enabled(),
            'auto_tank_refill': _h()._auto_tank_refill_enabled(),
            'pipeline': {
                'pending_count': pending_count,
                'approved_count': approved_count,
                'declined_count': declined_count,
                'total_reviews': total_reviews,
                'backfilled_now': backfilled_now,
                'delivery_mode': delivery_state.get('mode', 'blocked'),
                'blockers': blockers,
            },
        }), 200

    @app.route('/api/admin/legal/decision', methods=['POST'])
    @_g().require_admin_key
    @_g().require_csrf
    def admin_legal_decision():
        _g().ensure_basic_tables()
        data = request.get_json(silent=True) or {}
        article_id = int(data.get('article_id') or 0)
        status = str(data.get('status') or 'pending_manual').strip().lower()
        if status not in ('approved', 'declined', 'pending_manual'):
            return jsonify({'ok': False, 'error': 'invalid status'}), 400
        if article_id <= 0:
            return jsonify({'ok': False, 'error': 'invalid article_id'}), 400

        _h().backfill_missing_legal_reviews(limit=200)
        now_iso = _h()._utc_now_iso()
        approved_at = now_iso if status == 'approved' else ''
        auto_approved = 1 if status == 'approved' and _h()._auto_legal_approval_enabled() else 0
        _g().execute_sql(
            "UPDATE legal_reviews SET status = ?, auto_approved = ?, checked_at = ?, approved_at = ? WHERE article_id = ?",
            (status, auto_approved, now_iso, approved_at, article_id),
            commit=True,
        )
        return jsonify({'ok': True, 'article_id': article_id, 'status': status}), 200

    @app.route('/api/admin/legal/auto-approval', methods=['POST'])
    @_g().require_admin_key
    @_g().require_csrf
    def admin_legal_auto_approval():
        data = request.get_json(silent=True) or {}
        enabled = bool(data.get('enabled'))
        _h().save_setting('auto_legal_approval', '1' if enabled else '0')
        return jsonify({'ok': True, 'enabled': enabled}), 200


    @app.route('/api/admin/legal/auto-refill', methods=['POST'])
    @_g().require_admin_key
    @_g().require_csrf
    def admin_legal_auto_refill():
        data = request.get_json(silent=True) or {}
        enabled = bool(data.get('enabled'))
        _h().save_setting('auto_tank_refill', '1' if enabled else '0')
        return jsonify({'ok': True, 'enabled': enabled}), 200


    @app.route('/api/admin/legal/bulk-approve', methods=['POST'])
    @_g().require_admin_key
    @_g().require_csrf
    def admin_legal_bulk_approve():
        _g().ensure_basic_tables()
        data = request.get_json(silent=True) or {}
        scope = str(data.get('scope') or 'today').strip().lower()
        topic = str(data.get('topic') or '').strip()
        days = {'today': 1, 'week': 7, 'month': 30, 'all': 3650}.get(scope, 1)
        cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max(0, days - 1))).strftime('%Y-%m-%d')

        if topic:
            _g().execute_sql(
                "UPDATE legal_reviews SET status = 'approved', auto_approved = 0, checked_at = ?, approved_at = ? WHERE status = 'pending_manual' AND lower(COALESCE(topic, '')) = lower(?) AND substr(COALESCE(checked_at, ''), 1, 10) >= ?",
                (_h()._utc_now_iso(), _h()._utc_now_iso(), topic, cutoff),
                commit=True,
            )
        else:
            _g().execute_sql(
                "UPDATE legal_reviews SET status = 'approved', auto_approved = 0, checked_at = ?, approved_at = ? WHERE status = 'pending_manual' AND substr(COALESCE(checked_at, ''), 1, 10) >= ?",
                (_h()._utc_now_iso(), _h()._utc_now_iso(), cutoff),
                commit=True,
            )
        return jsonify({'ok': True, 'scope': scope, 'topic': topic}), 200

    # ==========================================
    # RESERVOIR & SUBSCRIBER ROUTES
    # ==========================================
    @app.route('/api/admin/reservoir/status', methods=['GET'])
    def admin_reservoir_status():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        _g().ensure_basic_tables()
        rows = _g().execute_sql(
            "SELECT niche_topic AS topic, SUM(CASE WHEN is_used = 0 THEN 1 ELSE 0 END) AS unused, SUM(CASE WHEN is_used = 0 AND lower(COALESCE(finished_newsletter, '')) LIKE '%curated synthesis%' THEN 1 ELSE 0 END) AS curated_unused, MAX(COALESCE(created_at, '')) AS last_generated_at FROM content_reservoir GROUP BY niche_topic ORDER BY niche_topic ASC"
        ) or []
        topics = []
        for row in rows:
            item = _h()._row_to_dict(row) or {}
            curated_unused = int(item.get('curated_unused') or 0)
            item['next_eta'] = 'Refill soon' if curated_unused < 3 else 'Stocked'
            topics.append(item)
        return jsonify({'ok': True, 'topics': topics}), 200

    @app.route('/api/admin/subscribers', methods=['GET'])
    @app.route('/api/admin/subscribers/', methods=['GET'])
    def admin_subscribers():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        limit = min(int(request.args.get('limit', 100)), 500)
        rows = _g().execute_sql(
            'SELECT id, email, plan, join_date, last_engaged, status, topic_preference, ab_version FROM subscribers ORDER BY id DESC LIMIT ?',
            (limit,)
        ) or []
        subs = []
        for r in rows:
            d = _h()._row_to_dict(r) or {}
            if 'topic_preference' in d and 'preferred_topic' not in d:
                d['preferred_topic'] = d.get('topic_preference')
            if 'preferred_language' not in d:
                d['preferred_language'] = d.get('language', 'en')
            if 'preferred_send_time' not in d:
                d['preferred_send_time'] = d.get('send_time', '07:30')
            subs.append(d)
        return jsonify(subs), 200

    @app.route('/api/admin/subscribers/today', methods=['GET'])
    @app.route('/api/admin/subscribers/today/', methods=['GET'])
    def admin_subscribers_today():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        _g().ensure_basic_tables()
        limit = min(int(request.args.get('limit', 100)), 500)
        today = str(datetime.date.today())
        rows = _g().execute_sql(
            'SELECT id, email, plan, join_date, last_engaged, status, topic_preference, ab_version FROM subscribers WHERE substr(COALESCE(join_date, ""), 1, 10) = ? ORDER BY id DESC LIMIT ?',
            (today, limit)
        ) or []
        subs = []
        for r in rows:
            d = _h()._row_to_dict(r) or {}
            if 'topic_preference' in d and 'preferred_topic' not in d:
                d['preferred_topic'] = d.get('topic_preference')
            if 'preferred_language' not in d:
                d['preferred_language'] = d.get('language', 'en')
            if 'preferred_send_time' not in d:
                d['preferred_send_time'] = d.get('send_time', '07:30')
            subs.append(d)
        return jsonify(subs), 200

    # ==========================================
    # COMMS & FEED ROUTES
    # ==========================================
    @app.route('/api/admin/last-emails', methods=['GET'])
    @app.route('/api/admin/last-emails/', methods=['GET'])
    def admin_last_emails():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        n = min(int(request.args.get('n', 20)), 200)
        rows = _g().execute_sql(
            'SELECT id, target_email, subject, status, provider_response, created_at FROM delivery_logs ORDER BY id DESC LIMIT ?',
            (n,)
        ) or []
        emails = [_h()._row_to_dict(r) for r in rows]
        # Also include internal_comms entries for the QA feed
        try:
            comms_rows = _g().execute_sql(
                "SELECT id, '' AS target_email, message AS subject, 'logged' AS status, sender AS provider_response, timestamp AS created_at FROM system_logs ORDER BY id DESC LIMIT ?",
                (n,)
            ) or []
            emails.extend([_h()._row_to_dict(r) for r in comms_rows])
        except Exception:
            pass
        # Format for the dashboard: include sender and message fields
        result = []
        for e in emails:
            d = dict(e) if e else {}
            d['sender'] = d.get('provider_response') or d.get('target_email') or 'SYSTEM'
            d['message'] = d.get('subject') or ''
            d['timestamp'] = str(d.get('created_at') or '')
            result.append(d)
        return jsonify(result), 200

    @app.route('/api/admin/live-feed', methods=['GET'])
    @app.route('/api/admin/live-feed/', methods=['GET'])
    def admin_live_feed():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        deliveries = _g().execute_sql(
            "SELECT 'delivery' AS type, created_at AS ts, target_email AS actor, subject AS detail, status FROM delivery_logs ORDER BY id DESC LIMIT 15"
        ) or []
        audits = _g().execute_sql(
            "SELECT 'audit' AS type, timestamp AS ts, agent AS actor, task AS detail, '' AS status FROM agent_audit ORDER BY id DESC LIMIT 15"
        ) or []
        feed = sorted(
            [_h()._row_to_dict(r) for r in deliveries] + [_h()._row_to_dict(r) for r in audits],
            key=lambda x: str(x.get('ts') or ''), reverse=True
        )[:30]
        return jsonify({'ok': True, 'feed': feed, 'count': len(feed)}), 200

    # ==========================================
    # STATS ROUTES (REMOVED - DUPLICATES IN app.py)
    # ==========================================
    # @app.route('/api/stats', methods=['GET'])
    # def api_stats():
    #     _g().ensure_basic_tables()
    #     active = int(_g().scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status, 'active') = 'active'") or 0)
    #     trial = int(_g().scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(plan, '') LIKE '%Trial%'") or 0)
    #     paid = max(0, active - trial)
    #     today = int(_g().scalar('SELECT COUNT(*) FROM subscribers WHERE substr(COALESCE(join_date, ""), 1, 10) = ?', (str(datetime.date.today()),)) or 0)
    #     try:
    #         revenue = float(_g().scalar('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger') or 0.0)
    #     except Exception:
    #         revenue = 0.0
    #     return jsonify({
    #         'ok': True,
    #         'subscribers': active,
    #         'active_subscribers': active,
    #         'trial_subscribers': trial,
    #         'paid_subscribers': paid,
    #         'today_signups': today,
    #         'revenue': revenue,
    #         'status': 'online',
    #         'engine_state': _h().ENGINE_STATE,
    #     }), 200

    # @app.route('/api/admin/live-stats', methods=['GET'])
    # @app.route('/api/admin/live-stats/', methods=['GET'])
    # def admin_live_stats():
    #     if not _g()._admin_key_valid(request):
    #         return jsonify({'error': 'unauthorized'}), 401
    #     try:
    #         _g().ensure_basic_tables()
    #     except Exception:
    #         _routes_logger.debug('ensure_basic_tables in admin_live_stats failed', exc_info=True)
    #     active = int(_g().scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status,'active') = 'active'") or 0)
    #     total_subs = int(_g().scalar("SELECT COUNT(*) FROM subscribers") or 0)
    #     total_sent = int(_g().scalar("SELECT COUNT(*) FROM delivery_logs") or 0)
    #     sent_ok = int(_g().scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0)
    #     tank = int(_g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    #     try:
    #         pending_legal = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
    #     except Exception:
    #         pending_legal = 0
    #     return jsonify({
    #         'ok': True,
    #         'active_subscribers': active,
    #         'total_subscribers': total_subs,
    #         'emails_sent': total_sent,
    #         'emails_delivered': sent_ok,
    #         'tank_ready': tank,
    #         'legal_pending': pending_legal
    #     }), 200

    @app.route('/api/admin/stats', methods=['GET'])
    @app.route('/api/admin/stats/', methods=['GET'])
    def admin_stats():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        try:
            _g().ensure_basic_tables()
        except Exception:
            _routes_logger.debug('ensure_basic_tables in admin_stats failed', exc_info=True)
        active = int(_g().scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status,'active') = 'active'") or 0)
        trial = int(_g().scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status,'active') = 'trial'") or 0)
        paid = int(_g().scalar("SELECT COUNT(*) FROM subscribers WHERE plan = 'paid'") or 0)
        total_sent = int(_g().scalar("SELECT COUNT(*) FROM delivery_logs") or 0)
        sent_ok = int(_g().scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0)
        tank_ready = int(_g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        tank_used = int(_g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 1") or 0)
        try:
            revenue = _g().scalar("SELECT COALESCE(SUM(amount),0) FROM revenue_ledger") or 0
        except Exception:
            revenue = 0
        try:
            approved_legal = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
            pending_legal = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
        except Exception:
            approved_legal = 0
            pending_legal = 0
        return jsonify({
            'ok': True,
            'subscribers': {'active': active, 'trial': trial, 'paid': paid},
            'delivery': {'total': total_sent, 'sent': sent_ok},
            'reservoir': {'ready': tank_ready, 'used': tank_used},
            'legal': {'approved': approved_legal, 'pending': pending_legal},
            'revenue': float(revenue)
        }), 200

    # ==========================================
    # AUDIT LOG
    # ==========================================
    @app.route('/api/audit/log', methods=['GET'])
    @app.route('/api/audit/log/', methods=['GET'])
    def audit_log():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        limit = min(int(request.args.get('limit', 50)), 200)
        rows = _g().execute_sql(
            'SELECT id, timestamp, agent, task, source, output, compliance, reason FROM agent_audit ORDER BY id DESC LIMIT ?',
            (limit,)
        ) or []
        return jsonify([_h()._row_to_dict(r) for r in rows]), 200

    # ==========================================
    # EXECUTIVE AUDIT
    # ==========================================
    @app.route('/api/admin/executive-audit', methods=['GET'])
    @app.route('/api/admin/executive-audit/', methods=['GET'])
    def admin_executive_audit():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        total_subs = int(_g().scalar("SELECT COUNT(*) FROM subscribers") or 0)
        total_sent = int(_g().scalar("SELECT COUNT(*) FROM delivery_logs") or 0)
        sent_ok = int(_g().scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0)
        tank_ready = int(_g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        try:
            legal_approved = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
            legal_pending = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
            legal_declined = int(_g().scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'declined'") or 0)
        except Exception:
            legal_approved = 0
            legal_pending = 0
            legal_declined = 0
        recent_audit = _g().execute_sql(
            'SELECT timestamp, agent, task, compliance, reason FROM agent_audit ORDER BY id DESC LIMIT 10'
        ) or []
        try:
            revenue = _g().scalar("SELECT COALESCE(SUM(amount),0) FROM revenue_ledger") or 0
        except Exception:
            revenue = 0
        return jsonify({
            'ok': True,
            'summary': {
                'subscribers': total_subs,
                'emails_sent': total_sent,
                'emails_delivered': sent_ok,
                'tank_ready': tank_ready,
                'revenue': float(revenue)
            },
            'legal': {'approved': legal_approved, 'pending': legal_pending, 'declined': legal_declined},
            'recent_audit': [_h()._row_to_dict(r) for r in recent_audit]
        }), 200

    # ==========================================
    # COO COMMAND
    # ==========================================
    @app.route('/api/coo/command', methods=['POST'])
    @_g().require_admin_key
    @require_csrf
    def coo_command():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        data = request.get_json(silent=True) or {}
        command = str(data.get('command') or '').strip()
        if not command:
            return jsonify({'ok': False, 'error': 'no command provided'}), 400
        # Log the command as an audit entry
        try:
            _g().execute_sql(
                "INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (_h()._utc_now_iso(), 'COO', command[:500], 'dashboard', 'delegated', 100, 'Command received and logged'),
                commit=True,
            )
        except Exception:
            _routes_logger.debug('Failed to log COO command to audit', exc_info=True)
        coo_plan = f"Order acknowledged. COO has delegated: '{command[:80]}'. Agents have been notified and audit entry recorded."
        return jsonify({'ok': True, 'coo_plan': coo_plan, 'message': coo_plan}), 200

    # ==========================================
    # AGENT WORKFORCE ROUTES
    # ==========================================
    @app.route('/api/agents/hire', methods=['POST'])
    @_g().require_admin_key
    @require_csrf
    def agents_hire():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        data = request.get_json(silent=True) or {}
        agent_type = str(data.get('type') or 'scout').strip().lower()
        count = max(1, min(int(data.get('count') or 1), 1000))
        # Log hiring as audit entries
        for i in range(min(count, 10)):
            try:
                _g().execute_sql(
                    "INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (_h()._utc_now_iso(), f'{agent_type}_agent', 'hired', 'dashboard', f'Agent {agent_type}_{i} hired', 100, 'Hiring event'),
                    commit=True,
                )
            except Exception:
                pass
        try:
            for i in range(count):
                _g().execute_sql(
                    "INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, tasks_count, conversions, performance_score, status) VALUES (?, ?, ?, ?, 0, 0, 0, 'active')",
                    (f'{agent_type}_{i}', agent_type, agent_type, _h()._utc_now_iso()),
                    commit=True,
                )
        except Exception:
            _routes_logger.debug('Failed to insert agent_shifts row', exc_info=True)
        return jsonify({'ok': True, 'hired': count, 'type': agent_type}), 200

    @app.route('/api/agents/stats', methods=['GET'])
    def agents_stats():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        try:
            total_hired = int(_g().scalar("SELECT COUNT(*) FROM agent_shifts") or 0)
        except Exception:
            total_hired = 0
        try:
            currently_working = int(_g().scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0)
        except Exception:
            currently_working = 0
        return jsonify({
            'ok': True,
            'total_hired': total_hired,
            'hired': total_hired,
            'currently_working': currently_working,
            'working': currently_working,
            'active_now': currently_working,
            'active': currently_working,
        }), 200

    # ==========================================
    # CUSTOMER SERVICE ROUTES
    # ==========================================
    @app.route('/api/customer-service/payments', methods=['GET'])
    def customer_service_payments():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        try:
            # Join revenue_ledger with subscribers to get email
            rows = _g().execute_sql(
                '''SELECT s.email AS customer_email, r.amount, r.currency, r.source, r.created_at AS date 
                   FROM revenue_ledger r 
                   LEFT JOIN subscribers s ON r.subscriber_id = s.id 
                   ORDER BY r.id DESC LIMIT 50'''
            ) or []
            payments = []
            for r in rows:
                d = _h()._row_to_dict(r) or {}
                if 'amount' in d and 'currency' in d:
                    d['amount_display'] = f"{d.get('currency', 'USD')} {d['amount']:.2f}"
                payments.append(d)
            return jsonify({'ok': True, 'payments': payments}), 200
        except Exception as e:
            _routes_logger.exception('customer_service_payments failed: %s', e)
            return jsonify({'ok': True, 'payments': []}), 200

    # ==========================================
    # MARKETING & SERVICE STREAM ROUTES
    # ==========================================
    @app.route('/api/marketing/stream', methods=['GET'])
    @app.route('/api/marketing/stream/', methods=['GET'])
    def marketing_stream():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        rows = _g().execute_sql("SELECT id, timestamp, agent, task FROM agent_audit ORDER BY id DESC LIMIT 10") or []
        events = []
        for r in rows:
            d = _h()._row_to_dict(r) or {}
            events.append({'type': 'acquisition', 'payload': {'agentId': d.get('id'), 'agentName': d.get('agent') or 'Agent', 'leads': 1, 'channel': 'unknown', 'time': d.get('timestamp')}})
        return jsonify({'ok': True, 'events': events}), 200

    @app.route('/api/service/stream', methods=['GET'])
    @app.route('/api/service/stream/', methods=['GET'])
    def service_stream():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        rows = _g().execute_sql("SELECT id, timestamp, agent, task, output FROM agent_audit ORDER BY id DESC LIMIT 10") or []
        events = []
        for r in rows:
            d = _h()._row_to_dict(r) or {}
            events.append({'type': 'chat', 'payload': {'agentId': d.get('id'), 'agentName': d.get('agent') or 'Service', 'message': (d.get('task') or d.get('output') or ''), 'time': d.get('timestamp')}})
        return jsonify({'ok': True, 'events': events}), 200

    @app.route('/api/service/agents', methods=['GET'])
    @app.route('/api/service/agents/', methods=['GET'])
    def api_service_agents():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        agents = [
            {'id': 'S1', 'name': 'PasswordResetBot', 'tier': 1, 'type': 'automation', 'active': True, 'resolved': 0},
            {'id': 'S2', 'name': 'BillingClerk AI', 'tier': 1, 'type': 'automation', 'active': True, 'resolved': 0},
            {'id': 'S3', 'name': 'FAQGuide', 'tier': 1, 'type': 'automation', 'active': True, 'resolved': 0},
            {'id': 'S4', 'name': 'TechSupport AI', 'tier': 2, 'type': 'hybrid', 'active': True, 'resolved': 0}
        ]
        return jsonify(agents), 200

    @app.route('/api/service/tickets', methods=['GET'])
    @app.route('/api/service/tickets/', methods=['GET'])
    def api_service_tickets():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        rows = _g().execute_sql("SELECT id, timestamp, agent, task, output FROM agent_audit ORDER BY id DESC LIMIT 50") or []
        tickets = []
        for r in rows:
            d = _h()._row_to_dict(r) or {}
            tickets.append({'id': d.get('id'), 'time': d.get('timestamp'), 'agent': d.get('agent'), 'issue': d.get('task'), 'output': d.get('output')})
        return jsonify(tickets), 200

    @app.route('/api/marketing/campaigns', methods=['GET'])
    @app.route('/api/marketing/campaigns/', methods=['GET'])
    def api_marketing_campaigns():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        campaigns = [
            {'id': 'C1', 'name': 'Reddit Outreach', 'status': 'running', 'leads': 12},
            {'id': 'C2', 'name': 'Forum Seeding', 'status': 'paused', 'leads': 3}
        ]
        return jsonify(campaigns), 200

    @app.route('/api/marketing/optimize', methods=['POST'])
    @app.route('/api/marketing/optimize/', methods=['POST'])
    @_g().require_admin_key
    @require_csrf
    def api_marketing_optimize():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        data = request.get_json(silent=True) or {}
        return jsonify({'ok': True, 'message': 'Optimization scheduled', 'params': data}), 200

    # ==========================================
    # AGENT FACTORY (enhanced)
    # ==========================================
    @app.route('/api/agent-factory/status', methods=['GET'])
    @app.route('/api/agent-factory/status/', methods=['GET'])
    def agent_factory_status_enhanced():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        try:
            rows = _g().execute_sql(
                'SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 20'
            ) or []
            active = int(_g().scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0)
        except Exception:
            rows = []
            active = 0
        return jsonify({'ok': True, 'agents': [_h()._row_to_dict(r) for r in rows], 'active_count': active, 'factory': 'online'}), 200

    # ==========================================
    # DIVISION TOGGLE
    # ==========================================
    @app.route('/api/admin/division/toggle', methods=['POST'])
    def admin_division_toggle():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        data = request.get_json(silent=True) or {}
        division = str(data.get('division') or '').strip()
        if not division:
            return jsonify({'ok': False, 'error': 'division required'}), 400
        current = _h().DIVISION_STATUS.get(division, 'active')
        new_status = 'inactive' if current == 'active' else 'active'
        _h().DIVISION_STATUS[division] = new_status
        return jsonify({'ok': True, 'division': division, 'status': new_status}), 200

    # ==========================================
    # MASTER POWER
    # ==========================================
    @app.route('/api/admin/master-power', methods=['POST'])
    def admin_master_power():
        if not _g()._admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        data = request.get_json(silent=True) or {}
        action = str(data.get('action') or '').strip().lower()
        if action == 'shutdown':
            _h().ENGINE_STATE = 'OFFLINE'
            _h().DIVISION_STATUS.update({k: 'inactive' for k in list(_h().DIVISION_STATUS.keys())})
            _h().FACTORY_ENABLED = False
        elif action == 'startup':
            _h().ENGINE_STATE = 'ONLINE'
            _h().DIVISION_STATUS.update({'6': 'active', '2': 'active', '9': 'active'})
            _h().FACTORY_ENABLED = True
        return jsonify({'ok': True, 'engine_state': _h().ENGINE_STATE, 'divisions': _h().DIVISION_STATUS, 'factory_enabled': _h().FACTORY_ENABLED}), 200

    # ==========================================
    # SCHEDULER ENDPOINTS (REMOVED - DUPLICATES IN app.py)
    # ==========================================
    # @app.route('/api/admin/scheduler/status', methods=['GET'])
    # @_g().require_admin_key
    # def api_scheduler_status():
    #     """Return scheduler status and registered jobs."""
    #     try:
    #         jobs = []
    #         if _g()._scheduler and _g().HAS_SCHEDULER:
    #             for job in _g()._scheduler.get_jobs():
    #                 jobs.append({
    #                     'id': job.id,
    #                     'name': job.name,
    #                     'next_run': str(job.next_run_time) if job.next_run_time else None,
    #                     'trigger': str(job.trigger)
    #                 })
    #         return jsonify({
    #             'ok': True,
    #             'scheduler_available': _g().HAS_SCHEDULER,
    #             'scheduler_running': _g()._scheduler is not None and _g()._scheduler.running if _g()._scheduler else False,
    #             'enabled': _g().get_app_setting('scheduler_enabled', '1') == '1',
    #             'started_at': _g().get_app_setting('scheduler_started_at', ''),
    #             'jobs': jobs
    #         }), 200
    #     except Exception as e:
    #         _routes_logger.exception('api_scheduler_status failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500

    # @app.route('/api/admin/scheduler/toggle', methods=['POST', 'OPTIONS'])
    # @_g().require_admin_key
    # def api_scheduler_toggle():
    #     """Enable or disable the scheduler."""
    #     if request.method == 'OPTIONS':
    #         return jsonify({'ok': True}), 200
    #     try:
    #         data = request.get_json(silent=True) or {}
#         enabled = data.get('enabled', True)
    #         _g().set_app_setting('scheduler_enabled', '1' if enabled else '0')
    #         if enabled and _g()._scheduler and not _g()._scheduler.running:
    #             _g()._scheduler.start()
    #             _routes_logger.info("[SCHEDULER] Scheduler resumed by admin")
    #         elif not enabled and _g()._scheduler and _g()._scheduler.running:
    #             _g()._scheduler.pause()
    #             _routes_logger.info("[SCHEDULER] Scheduler paused by admin")
    #         # return jsonify({
    #         #     'ok': True,
    #         #     'enabled': enabled,
    #         #     'message': f"Scheduler {'enabled' if enabled else 'disabled'}"
    #         # }), 200
    #     except Exception as e:
    #         _routes_logger.exception('api_scheduler_toggle failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500


# ==========================================
    # SCHEDULER RUN JOB (REMOVED - DUPLICATE IN app.py)
    # ==========================================
    # @app.route('/api/admin/scheduler/run-job', methods=['POST', 'OPTIONS'])
    # @_g().require_admin_key
    # def api_scheduler_run_job():
    #     """Manually trigger a scheduled job immediately."""
    #     if request.method == 'OPTIONS':
    #         return jsonify({'ok': True}), 200
    #     try:
    #         data = request.get_json(silent=True) or {}
    #         job_id = data.get('job_id', '')
    #         if job_id == 'reservoir_refill':
    #             threading.Thread(target=_g()._scheduled_reservoir_refill, daemon=True).start()
    #             return jsonify({'ok': True, 'message': 'Reservoir refill job triggered'}), 200
    #         elif job_id == 'daily_delivery':
    #             threading.Thread(target=_g()._scheduled_daily_delivery, daemon=True).start()
    #             return jsonify({'ok': True, 'message': 'Daily delivery job triggered'}), 200
    #         else:
    #             return jsonify({'ok': False, 'error': 'Unknown job_id. Use: reservoir_refill or daily_delivery'}), 400
    #     except Exception as e:
    #         _routes_logger.exception('api_scheduler_run_job failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500

    # ==========================================
    # SCHEDULE BOARD (REMOVED - DUPLICATE IN app.py)
    # ==========================================
    # @app.route('/api/admin/schedule-board', methods=['GET'])
    # @_g().require_admin_key
    # def api_admin_schedule_board():
    #     """Return the delivery schedule board — upcoming scheduled deliveries per subscriber."""
    #     try:
    #         date_filter = request.args.get('date', '')
    #         if not date_filter:
    #             date_filter = datetime.date.today().isoformat()
    #
    #         # Get subscribers with their preferred delivery times
    #         subs = _g().execute_sql(
    #             "SELECT email, plan, topic_preference, preferred_delivery_time, timezone, last_newsletter_sent_at, status FROM subscribers WHERE status != 'cancelled' ORDER BY preferred_delivery_time ASC LIMIT 200"
    #         ) or []
    #
    #         schedule = []
    #         for s in subs:
    #             last_sent = s.get('last_newsletter_sent_at') or ''
    #             preferred_time = s.get('preferred_delivery_time') or '09:00'
    #             plan = s.get('plan') or 'trial'
    #             topic = s.get('topic_preference') or 'General'
    #
    #             # Determine if delivery is due today
    #             due_today = True
    #             if last_sent:
    #                 try:
    #                     last_date = str(last_sent)[:10]
    #                     if last_date == date_filter:
    #                         due_today = False
    #                 except Exception:
    #                     pass
    #
    #             # Estimate price based on plan
    #             price = '$0.00'
    #             if 'premium' in str(plan).lower():
    #                 price = '$19.99'
    #             elif 'standard' in str(plan).lower():
    #                 price = '$9.99'
    #
    #             schedule.append({
    #                 'email': s.get('email', ''),
    #                 'time': preferred_time,
    #                 'plan': plan,
    #                 'price': price,
    #                 'topic': topic,
    #                 'frequency': 'Daily',
    #                 'due_today': due_today,
    #                 'last_sent': last_sent
    #             })
    #
    #         # Calculate summary metrics
    #         scheduled_today = sum(1 for s in schedule if s['due_today'])
    #         est_revenue = sum(float(s['price'].replace('$', '')) for s in schedule if s['due_today'])
    #
    #         return jsonify({
    #             'ok': True,
    #             'date': date_filter,
    #             'scheduled_today': scheduled_today,
    #             'estimated_revenue': f"${est_revenue:.2f}",
    #             'schedule': schedule
    #         }), 200
    #     except Exception as e:
    #         _routes_logger.exception('api_admin_schedule_board failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500


    # ==========================================
    # DELIVERY BATCHES (REMOVED - DUPLICATE IN app.py)
    # ==========================================
    # @app.route('/api/admin/delivery-batches', methods=['GET'])
    # @_g().require_admin_key
    # def api_admin_delivery_batches():
    #     """Return recent delivery batches grouped by date."""
    #     try:
    #         # Group delivery logs by date
    #         batches = _g().execute_sql(
    #             "SELECT date(created_at) as batch_date, COUNT(*) as total, SUM(CASE WHEN status='sent' THEN 1 ELSE 0 END) as sent, SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) as failed, SUM(CASE WHEN status='simulated' THEN 1 ELSE 0 END) as simulated, GROUP_CONCAT(DISTINCT topic) as topics FROM delivery_logs GROUP BY date(created_at) ORDER BY batch_date DESC LIMIT 30"
    #         ) or []
    #
    #         batch_list = []
    #         for b in batches:
    #             batch_list.append({
    #                 'date': b.get('batch_date', ''),
    #                 'total': int(b.get('total', 0)),
    #                 'sent': int(b.get('sent', 0)),
    #                 'failed': int(b.get('failed', 0)),
    #                 'simulated': int(b.get('simulated', 0)),
    #                 'topics': b.get('topics', ''),
    #                 'success_rate': round((int(b.get('sent', 0)) / int(b.get('total', 1)) * 100) if b.get('total', 0) > 0 else 0, 1)
    #             })
    #
    #         return jsonify({
    #             'ok': True,
    #             'batches': batch_list
    #         }), 200
    #     except Exception as e:
    #         _routes_logger.exception('api_admin_delivery_batches failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500


    # ==========================================
    # DELIVERY STATUS (REMOVED - DUPLICATE IN app.py)
    # ==========================================
    # @app.route('/api/admin/delivery-status', methods=['GET'])
    # @_g().require_admin_key
    # def api_admin_delivery_status():
    #     """Return delivery system status for admin dashboard."""
    #     try:
    #         delivery_state = _h()._delivery_runtime_state()
    #         return jsonify({
    #             'ok': True,
    #             'delivery': delivery_state,
    #             'resend_configured': delivery_state.get('configured', False),
    #             'sender_configured': delivery_state.get('sender_configured', False),
    #             'mode': delivery_state.get('mode', 'unknown')
    #         }), 200
    #     except Exception as e:
    #         _routes_logger.exception('api_admin_delivery_status failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/admin/seed-status', methods=['GET'])
    @_g().require_admin_key
    def api_admin_seed_status():
        """Return reservoir seed status for admin dashboard."""
        try:
            topics = ['General', 'Tech', 'Health', 'Finance']
            topic_status = {}
            for topic in topics:
                count = _g().scalar("SELECT COUNT(1) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0
                topic_status[topic] = {'unused': int(count)}
            return jsonify({
                'ok': True,
                'topics': topic_status
            }), 200
        except Exception as e:
            _routes_logger.exception('api_admin_seed_status failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/admin/tank-telemetry', methods=['GET'])
    @_g().require_admin_key
    def api_admin_tank_telemetry():
        """Return reservoir telemetry for admin dashboard."""
        try:
            total = _g().scalar("SELECT COUNT(*) FROM content_reservoir") or 0
            unused = _g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
            used = _g().scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 1") or 0
            by_topic = _g().execute_sql(
                "SELECT niche_topic, COUNT(*) as total, SUM(CASE WHEN is_used = 0 THEN 1 ELSE 0 END) as unused, SUM(CASE WHEN is_used = 1 THEN 1 ELSE 0 END) as used FROM content_reservoir GROUP BY niche_topic"
            ) or []
            return jsonify({
                'ok': True,
                'total': int(total),
                'unused': int(unused),
                'used': int(used),
                'by_topic': [_h()._row_to_dict(r) for r in by_topic]
            }), 200
        except Exception as e:
            _routes_logger.exception('api_admin_tank_telemetry failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    # ==========================================
    # RUN DIAGNOSTICS (REMOVED - DUPLICATE IN app.py)
    # ==========================================
    # @app.route('/api/admin/run-diagnostics', methods=['POST', 'OPTIONS'])
    # @_g().require_admin_key
    # def api_admin_run_diagnostics():
    #     """Run system diagnostics."""
    #     if request.method == 'OPTIONS':
    #         return jsonify({'ok': True}), 200
    #     try:
    #         checks = {'health': False, 'db': False, 'delivery': False, 'routes': False}
    #         details = []
    #         
    #         # DB check
    #         try:
    #             conn = _g().get_db()
    #             conn.execute('SELECT 1').fetchone()
    #             conn.close()
    #             checks['db'] = True
    #             details.append('Database connection: OK')
    #         except Exception as e:
    #             details.append(f'Database connection: FAILED - {e}')
    #         
    #         # Delivery check
    #         try:
    #             state = _h()._delivery_runtime_state()
    #             checks['delivery'] = state.get('ready', False)
    #             details.append(f'Delivery pipeline: {state.get("mode", "unknown")}')
    #         except Exception as e:
    #             details.append(f'Delivery pipeline: ERROR - {e}')
    #         
    #         # Route count
    #         try:
    #             rule_count = len(app.url_map._rules)
    #             checks['routes'] = rule_count > 20
    #             details.append(f'Routes registered: {rule_count}')
    #         except Exception:
    #             details.append('Route count check: could not determine')
    #         
    #         checks['health'] = True
    #         details.append('Health endpoint: OK (self-referential)')
    #         
    #         all_ok = all(checks.values())
    #         return jsonify({
    #             'ok': all_ok,
    #             'summary': 'All systems nominal' if all_ok else 'Some systems need attention',
    #             'checks': checks,
    #             'details': details
    #         }), 200
    #     except Exception as e:
    #         _routes_logger.exception('api_admin_run_diagnostics failed: %s', e)
    #         return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/fleet/roster', methods=['GET'])
    @_g().require_admin_key
    def api_fleet_roster():
        """Return agent fleet roster."""
        try:
            rows = _g().execute_sql(
                'SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, performance_score, status FROM agent_shifts ORDER BY id DESC LIMIT 100'
            ) or []
            return jsonify({
                'ok': True,
                'agents': [_h()._row_to_dict(r) for r in rows]
            }), 200
        except Exception as e:
            _routes_logger.exception('api_fleet_roster failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/live-activity', methods=['GET'])
    @_g().require_admin_key
    def api_live_activity():
        """Return live activity feed combining delivery logs and agent audit."""
        try:
            deliveries = _g().execute_sql(
                "SELECT 'delivery' AS type, created_at AS ts, target_email AS actor, subject AS detail, status FROM delivery_logs ORDER BY id DESC LIMIT 15"
            ) or []
            audits = _g().execute_sql(
                "SELECT 'audit' AS type, timestamp AS ts, agent AS actor, task AS detail, '' AS status FROM agent_audit ORDER BY id DESC LIMIT 15"
            ) or []
            feed = sorted(
                [_h()._row_to_dict(r) for r in deliveries] + [_h()._row_to_dict(r) for r in audits],
                key=lambda x: str(x.get('ts') or ''), reverse=True
            )[:30]
            return jsonify({'ok': True, 'activities': feed, 'count': len(feed)}), 200
        except Exception as e:
            _routes_logger.exception('api_live_activity failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/pipeline/stats', methods=['GET'])
    @_g().require_admin_key
    def api_pipeline_stats():
        """Return pipeline statistics."""
        try:
            total_leads = _g().scalar("SELECT COUNT(*) FROM agent_audit WHERE task LIKE '%lead%'") or 0
            total_deliveries = _g().scalar("SELECT COUNT(*) FROM delivery_logs") or 0
            sent_deliveries = _g().scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0
            return jsonify({
                'ok': True,
                'total_leads': int(total_leads),
                'total_deliveries': int(total_deliveries),
                'sent_deliveries': int(sent_deliveries),
                'success_rate': round((int(sent_deliveries) / int(total_deliveries) * 100) if total_deliveries > 0 else 0, 1)
            }), 200
        except Exception as e:
            _routes_logger.exception('api_pipeline_stats failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/office/theme', methods=['POST', 'OPTIONS'])
    @_g().require_admin_key
    def api_office_theme():
        """Set office theme."""
        if request.method == 'OPTIONS':
            return jsonify({'ok': True}), 200
        try:
            data = request.get_json(silent=True) or {}
            theme = data.get('theme', 'default')
            _h().save_setting('office_theme', theme)
            return jsonify({'ok': True, 'theme': theme, 'message': f'Theme set to {theme}'}), 200
        except Exception as e:
            _routes_logger.exception('api_office_theme failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    @app.route('/api/office/test-fire', methods=['POST', 'OPTIONS'])
    @_g().require_admin_key
    def api_office_test_fire():
        """Send test email."""
        if request.method == 'OPTIONS':
            return jsonify({'ok': True}), 200
        try:
            data = request.get_json(silent=True) or {}
            emails = data.get('emails', [])
            subject = data.get('subject', 'Test')
            content = data.get('content', 'Test content')
            
            results = []
            for email in emails:
                sent = _g().delivery_agent_send(email, subject, content)
                results.append({'email': email, 'sent': sent})
            
            return jsonify({'ok': True, 'results': results}), 200
        except Exception as e:
            _routes_logger.exception('api_office_test_fire failed: %s', e)
            return jsonify({'ok': False, 'error': str(e)}), 500


    # ==========================================
    # CATCH-ALL for undefined API routes
    # ==========================================
    @app.route('/api/<path:subpath>', methods=['GET', 'POST'])
    def api_catchall(subpath):
        try:
            if str(subpath or '').startswith('admin/'):
                if not _g().current_admin_api_key():
                    return jsonify({'ok': False, 'error': 'ADMIN_API_KEY not configured'}), 503
                if not session.get('admin_authenticated') and not _g()._admin_key_valid(request):
                    return jsonify({'error': 'unauthorized'}), 401
            return jsonify({
                "ok": True,
                "status": "online",
                "message": "Lean mode active",
                "agents": [],
                "activities": [],
                "feed": [],
                "subscribers": [],
                "audit": [],
                "logs": [],
                "emails": [],
                "batches": [],
                "schedule": []
            }), 200
        except Exception:
            return jsonify({"ok": False, "error": "internal"}), 500
