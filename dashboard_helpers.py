
# ==========================================
# DASHBOARD HELPER FUNCTIONS (restored from backup)
# ==========================================
import datetime
import os
import re

ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {'6': 'active', '2': 'active', '9': 'active'}
FACTORY_ENABLED = True

def _g():
    """Safe lazy loader for the app module to prevent circular dependency."""
    try:
        import app
        return app
    except ImportError:
        return None

def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _row_to_dict(row):
    if row is None:
        return None
    try:
        return {key: row[key] for key in row.keys()}
    except Exception:
        try:
            return dict(row)
        except Exception:
            return None


def _extract_title_from_html(fragment):
    """Safely extract a title from an HTML fragment, falling back to a plain text snippet."""
    text = str(fragment or '')
    match = re.search(r'<h[12][^>]*>(.*?)</h[12]>', text, flags=re.I | re.S)
    if match:
        title = re.sub(r'<[^>]+>', ' ', match.group(1))
        return re.sub(r'\s+', ' ', title).strip() or 'Newsletter Edition'
    plain = re.sub(r'<[^>]+>', ' ', text)
    plain = re.sub(r'\s+', ' ', plain).strip()
    return plain[:80] if plain else 'Newsletter Edition'


def _get_setting(key, default=''):
    try:
        value = _g().scalar('SELECT value FROM app_settings WHERE key = ?', (str(key),))
        return str(value if value is not None else default)
    except Exception:
        return str(default)


def save_setting(key, value):
    _g().execute_sql(
        'INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)',
        (str(key), str(value), _utc_now_iso()),
        commit=True,
    )
    return True


def current_resend_api_key():
    return (os.environ.get('RESEND_API_KEY') or os.environ.get('RESEND_API') or '').strip()


def _delivery_runtime_state():
    api_key = current_resend_api_key()
    sender_email = (os.environ.get('SENDER_EMAIL') or '').strip()
    sender_name = (os.environ.get('SENDER_DISPLAY_NAME') or 'Silvius Empire').strip() or 'Silvius Empire'
    simulation_allowed = str(
        os.environ.get('SIMULATE_DELIVERY')
        or os.environ.get('ALLOW_SIMULATE_DELIVERY')
        or os.environ.get('ALLOW_SIMULATED_SENDS')
        or os.environ.get('ALLOW_SIMULATION')
        or ''
    ).strip().lower() in ('1', 'true', 'yes', 'on')
    configured = bool(api_key)
    sender_configured = bool(sender_email)
    ready = bool((configured and sender_configured) or simulation_allowed)
    mode = 'live' if (configured and sender_configured) else ('simulated' if simulation_allowed else 'blocked')
    from_address = f"{sender_name} <{sender_email}>" if sender_email else sender_name
    return {
        'ready': ready,
        'configured': configured,
        'sender_configured': sender_configured,
        'simulation_allowed': simulation_allowed,
        'mode': mode,
        'provider': 'resend',
        'sender_email': sender_email,
        'from_address': from_address,
    }


def _auto_legal_approval_enabled():
    env_value = str(os.environ.get('AUTO_LEGAL_APPROVAL', '1')).strip().lower()
    default_enabled = env_value not in ('0', 'false', 'no', 'off')
    return _get_setting('auto_legal_approval', '1' if default_enabled else '0') == '1'


def _auto_tank_refill_enabled():
    env_value = str(os.environ.get('AUTO_TANK_REFILL', '1')).strip().lower()
    default_enabled = env_value not in ('0', 'false', 'no', 'off')
    return _get_setting('auto_tank_refill', '1' if default_enabled else '0') == '1'


def _resolve_compliance_result(compliance_result):
    """Normalize compliance responses so callers can route tuple or dictionary payloads safely."""
    if isinstance(compliance_result, dict):
        status = str(compliance_result.get('status') or '').strip().lower()
        is_compliant = bool(compliance_result.get('auto_approved', 0) == 1 or status == 'approved')
        reason = str(compliance_result.get('notes') or compliance_result.get('reason') or 'No reason provided')
        return is_compliant, reason
    if isinstance(compliance_result, (list, tuple)):
        is_compliant = bool(compliance_result[0]) if len(compliance_result) > 0 else False
        reason = str(compliance_result[1]) if len(compliance_result) > 1 else 'No reason provided'
        return is_compliant, reason
    return False, 'Unexpected compliance response'


def backfill_missing_legal_reviews(limit=200):
    """Create legal review rows for reservoir items created before the legal gate existed."""
    try:
        rows = _g().execute_sql(
            "SELECT cr.id, COALESCE(cr.niche_topic, 'General Intelligence') AS topic, cr.finished_newsletter FROM content_reservoir cr LEFT JOIN legal_reviews lr ON lr.article_id = cr.id WHERE lr.article_id IS NULL ORDER BY cr.id DESC LIMIT ?",
            (max(1, min(int(limit or 200), 500)),),
        ) or []
    except Exception:
        rows = []

    created = 0
    for row in rows:
        article_id = row['id'] if hasattr(row, 'keys') else row[0]
        topic = row['topic'] if hasattr(row, 'keys') else row[1]
        html_blob = row['finished_newsletter'] if hasattr(row, 'keys') else row[2]
        display_title = _extract_title_from_html(html_blob)
        source_url = ''
        match = re.search(r"href=['\"](.*?)['\"]", str(html_blob or ''), flags=re.I)
        if match:
            source_url = match.group(1).strip()
        compliance_result = _g().evaluate_content_compliance(topic, source_url=source_url, html_content=html_blob)
        is_compliant, compliance_reason = _resolve_compliance_result(compliance_result)
        review = {
            'topic': str(topic or ''),
            'original_title': display_title,
            'display_title': display_title,
            'source_url': source_url,
            'source_domain': source_url,
            'image_mode': 'verified' if '<img ' in str(html_blob or '').lower() else 'missing',
            'text_mode': 'approved' if is_compliant else 'blocked',
            'status': 'approved' if is_compliant else 'rejected',
            'auto_approved': 1 if is_compliant else 0,
            'notes': compliance_reason,
            'checked_at': _utc_now_iso(),
        }
        if is_compliant:
            review['approved_at'] = review['checked_at']
        _g().record_legal_review(article_id, review)
        created += 1
    return created
