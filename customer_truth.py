"""Customer Truth — Fix-It-All Desk D (2026-12-10).

Closes T360-1/2/5/6, CC-2/CC-4 support, G-N3 support, retention
complaint flag + snapshots, and the grading re-render path.

CANONICAL subscriber_issues SHAPE (Desk D owns this — merge note for
Desk B and everyone else): the RICH shape is canonical, extended with
the simple shape's columns so both historical writers converge:

    id INTEGER PK, subscriber_id INTEGER (nullable), email TEXT,
    article_id INTEGER, issue_number INTEGER, subject TEXT,
    content TEXT, sent_at TEXT, status TEXT DEFAULT 'sent',
    grade TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP

db.py's simple (email, article_id, sent_at) definition and app.py's
rich definition both map onto this shape; ensure_subscriber_issues()
converges an existing book of EITHER shape additively (no row is
dropped, no column is renamed) and backfills email/subscriber_id
where the subscribers book can resolve them. Celery's post-send write
must go through record_subscriber_issue() — NEVER a bare INSERT
inside the send task's try (the T360-2 duplicate-send vector: the
simple-shape insert raised against the rich table AFTER a proven
send and celery retried the whole send).

All functions take a sqlite3 connection, house discipline (no app
imports). Every migration here is additive + idempotent, so Desk B's
additive provider_message_id work merges without conflict.
"""
import re
from datetime import datetime, timezone

CANONICAL_SUBSCRIBER_ISSUES_DDL = """
CREATE TABLE IF NOT EXISTS subscriber_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subscriber_id INTEGER,
    email TEXT,
    article_id INTEGER,
    issue_number INTEGER,
    subject TEXT,
    content TEXT,
    sent_at TEXT,
    status TEXT DEFAULT 'sent',
    grade TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
)"""

# column -> DDL fragment for additive convergence
_SUBSCRIBER_ISSUES_COLUMNS = {
    'subscriber_id': 'INTEGER', 'email': 'TEXT', 'article_id': 'INTEGER',
    'issue_number': 'INTEGER', 'subject': 'TEXT', 'content': 'TEXT',
    'sent_at': 'TEXT', 'status': "TEXT DEFAULT 'sent'", 'grade': 'TEXT',
    # NB: CURRENT_TIMESTAMP cannot be an ALTER-added default in SQLite.
    'created_at': 'TEXT',
}


def _cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _add_missing(conn, table, columns):
    have = _cols(conn, table)
    for name, ddl in columns.items():
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


# ---------------------------------------------------------------------
# 1. T360-2 — canonical subscriber_issues + convergence migration
# ---------------------------------------------------------------------
def ensure_subscriber_issues(conn, commit=True):
    """Create the canonical table, or converge an existing book of
    either historical shape onto it. Idempotent."""
    if not _table_exists(conn, 'subscriber_issues'):
        conn.execute(CANONICAL_SUBSCRIBER_ISSUES_DDL)
    else:
        _add_missing(conn, 'subscriber_issues', _SUBSCRIBER_ISSUES_COLUMNS)
    # Backfill the cross-links where the subscribers book resolves them.
    if _table_exists(conn, 'subscribers'):
        try:
            conn.execute(
                "UPDATE subscriber_issues SET email = (SELECT email FROM"
                " subscribers WHERE subscribers.id = subscriber_issues."
                "subscriber_id) WHERE email IS NULL AND subscriber_id"
                " IS NOT NULL")
            conn.execute(
                "UPDATE subscriber_issues SET subscriber_id = (SELECT id"
                " FROM subscribers WHERE subscribers.email ="
                " subscriber_issues.email) WHERE subscriber_id IS NULL"
                " AND email IS NOT NULL")
        except Exception:
            pass
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sub_issues_sub"
        " ON subscriber_issues(subscriber_id)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sub_issues_email"
        " ON subscriber_issues(email)")
    if commit:
        conn.commit()


def record_subscriber_issue(conn, email, article_id=None, subject=None,
                            content=None, status='sent'):
    """The ONE post-send subscriber_issues write (celery + beat safe).
    Converges the schema first, computes the per-subscriber issue
    number on the rich shape, and never raises into a send task —
    returns the row id or None."""
    try:
        ensure_subscriber_issues(conn, commit=False)
        sub_id = None
        if _table_exists(conn, 'subscribers'):
            row = conn.execute(
                "SELECT id FROM subscribers WHERE email = ?",
                (email,)).fetchone()
            sub_id = row[0] if row else None
        issue_number = None
        if sub_id is not None:
            row = conn.execute(
                "SELECT COALESCE(MAX(issue_number), 0) + 1 FROM"
                " subscriber_issues WHERE subscriber_id = ?",
                (sub_id,)).fetchone()
            issue_number = row[0]
        cur = conn.execute(
            "INSERT INTO subscriber_issues (subscriber_id, email,"
            " article_id, issue_number, subject, content, sent_at,"
            " status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sub_id, email, article_id, issue_number, subject,
             content, _now(), status))
        conn.commit()
        return cur.lastrowid
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------
# 2. T360-1 — sent-piece archive (user_vault) + delivery_logs.article_id
# ---------------------------------------------------------------------
def ensure_vault(conn, commit=True):
    if not _table_exists(conn, 'user_vault'):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS user_vault ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " subscriber_email TEXT, reservoir_id INTEGER,"
            " plan_tier TEXT, vault_html TEXT, delivered_at TEXT,"
            " delivery_log_id INTEGER, asset_id TEXT)")
    else:
        _add_missing(conn, 'user_vault', {
            'delivery_log_id': 'INTEGER', 'asset_id': 'TEXT'})
    if commit:
        conn.commit()


def archive_delivery(conn, email, html_content, article_id=None,
                     asset_id=None, delivery_log_id=None, plan_tier=None):
    """Write the FINAL rendered HTML for one delivery into user_vault
    and stamp article_id on the delivery_logs row. Idempotent per
    delivery_log_id. Returns the vault row id or None."""
    if not html_content:
        return None
    ensure_vault(conn, commit=False)
    if delivery_log_id is not None:
        row = conn.execute(
            "SELECT id FROM user_vault WHERE delivery_log_id = ?",
            (delivery_log_id,)).fetchone()
        if row:
            return row[0]
    cur = conn.execute(
        "INSERT INTO user_vault (subscriber_email, reservoir_id,"
        " plan_tier, vault_html, delivered_at, delivery_log_id,"
        " asset_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (email, article_id, plan_tier, html_content, _now(),
         delivery_log_id, asset_id))
    if delivery_log_id is not None and _table_exists(conn, 'delivery_logs'):
        if 'article_id' not in _cols(conn, 'delivery_logs'):
            conn.execute(
                "ALTER TABLE delivery_logs ADD COLUMN article_id INTEGER")
        if article_id is not None:
            conn.execute(
                "UPDATE delivery_logs SET article_id = ? WHERE id = ?"
                " AND (article_id IS NULL OR article_id = ?)",
                (article_id, delivery_log_id, article_id))
    conn.commit()
    return cur.lastrowid


def resolve_cited_piece(conn, email=None, article_id=None, asset_id=None,
                        delivery_log_id=None):
    """Reverse lookup: a cited issue resolves to the exact printed
    piece (the archived final HTML), not just the source body."""
    ensure_vault(conn, commit=False)
    q = "SELECT id, subscriber_email, reservoir_id, vault_html," \
        " delivered_at, delivery_log_id, asset_id FROM user_vault WHERE"
    clauses, params = [], []
    if delivery_log_id is not None:
        clauses.append("delivery_log_id = ?"); params.append(delivery_log_id)
    if asset_id is not None:
        clauses.append("asset_id = ?"); params.append(asset_id)
    if article_id is not None:
        clauses.append("reservoir_id = ?"); params.append(article_id)
    if email is not None:
        clauses.append("subscriber_email = ?"); params.append(email)
    if not clauses:
        return None
    row = conn.execute(q + " " + " AND ".join(clauses) +
                       " ORDER BY id DESC LIMIT 1", params).fetchone()
    if not row:
        return None
    return {'vault_id': row[0], 'email': row[1], 'article_id': row[2],
            'html': row[3], 'delivered_at': row[4],
            'delivery_log_id': row[5], 'asset_id': row[6]}


# ---------------------------------------------------------------------
# 3. T360-5 — Resend webhook delivery events + suppression intent
# ---------------------------------------------------------------------
def ensure_delivery_events(conn, commit=True):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS delivery_events ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " provider TEXT DEFAULT 'resend', provider_message_id TEXT,"
        " event_type TEXT NOT NULL, email TEXT, delivery_log_id INTEGER,"
        " occurred_at TEXT, raw TEXT,"
        " created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS suppression_intents ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT NOT NULL, reason TEXT NOT NULL,"
        " provider_message_id TEXT, source TEXT DEFAULT 'resend_webhook',"
        " created_at TEXT DEFAULT CURRENT_TIMESTAMP,"
        " applied INTEGER DEFAULT 0, UNIQUE(email, reason))")
    # Merge convergence (Desks B+D, 2026-12-10): send_integrity writes
    # the same timeline with event_at/detail columns — add any missing
    # ones so either module's CREATE order yields the superset.
    _ev = _cols(conn, 'delivery_events')
    for _c, _t in (('event_at', 'TEXT'), ('detail', 'TEXT'),
                   ('provider', "TEXT DEFAULT 'resend'"),
                   ('occurred_at', 'TEXT'), ('raw', 'TEXT'),
                   ('provider_message_id', 'TEXT'), ('email', 'TEXT'),
                   ('delivery_log_id', 'INTEGER')):
        if _c not in _ev:
            conn.execute(
                f"ALTER TABLE delivery_events ADD COLUMN {_c} {_t}")
    if commit:
        conn.commit()


_EVENT_MAP = {
    'email.delivered': 'delivered', 'email.opened': 'opened',
    'email.clicked': 'clicked', 'email.bounced': 'bounced',
    'email.complained': 'complained', 'email.sent': 'sent',
    'email.delivery_delayed': 'delivery_delayed',
    'email.failed': 'failed',
}


def handle_resend_event(conn, payload):
    """Record one signed Resend webhook event on the delivery_events
    timeline. Bounces/complaints write a suppression INTENT (Desk D's
    additive table — MERGE POINT: Desk B owns the suppression table;
    when theirs lands, suppression_intents rows with applied=0 are
    the hand-off queue) and, if a suppressions-shaped table already
    exists in the book, are applied there too. Opens/clicks refresh
    subscribers.last_engaged. Returns a result dict; never raises."""
    result = {'recorded': False, 'event_type': None,
              'suppression_intent': False}
    try:
        ensure_delivery_events(conn, commit=False)
        etype_raw = (payload or {}).get('type') or ''
        data = (payload or {}).get('data') or {}
        etype = _EVENT_MAP.get(etype_raw)
        if etype is None:
            result['ignored'] = etype_raw
            return result
        email = data.get('to') or data.get('email') or ''
        if isinstance(email, list):
            email = email[0] if email else ''
        email = str(email).strip().lower()
        msg_id = data.get('email_id') or data.get('id') or None
        log_id = None
        if msg_id and _table_exists(conn, 'delivery_logs') and \
                'provider_message_id' in _cols(conn, 'delivery_logs'):
            row = conn.execute(
                "SELECT id FROM delivery_logs WHERE provider_message_id"
                " = ?", (msg_id,)).fetchone()
            log_id = row[0] if row else None
        import json as _json
        conn.execute(
            "INSERT INTO delivery_events (provider_message_id,"
            " event_type, email, delivery_log_id, occurred_at, raw)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (msg_id, etype, email or None, log_id,
             data.get('created_at') or _now(),
             _json.dumps(data)[:2000]))
        result.update(recorded=True, event_type=etype,
                      delivery_log_id=log_id)
        if etype in ('bounced', 'complained') and email:
            reason = 'bounce' if etype == 'bounced' else 'complaint'
            conn.execute(
                "INSERT OR IGNORE INTO suppression_intents (email,"
                " reason, provider_message_id) VALUES (?, ?, ?)",
                (email, reason, msg_id))
            result['suppression_intent'] = True
            # Apply immediately wherever a suppression-shaped table
            # already exists (Desk B's, when merged).
            for tbl, col in (('suppressions', 'email'),
                             ('suppression_list', 'email')):
                if _table_exists(conn, tbl) and col in _cols(conn, tbl):
                    try:
                        conn.execute(
                            f"INSERT OR IGNORE INTO {tbl} ({col}, reason)"
                            " VALUES (?, ?)", (email, reason))
                        conn.execute(
                            "UPDATE suppression_intents SET applied = 1"
                            " WHERE email = ? AND reason = ?",
                            (email, reason))
                    except Exception:
                        pass
            if _table_exists(conn, 'subscribers'):
                try:
                    conn.execute(
                        "UPDATE subscribers SET status = 'unsubscribed'"
                        " WHERE email = ? AND status NOT IN"
                        " ('cancelled', 'unsubscribed')", (email,))
                except Exception:
                    pass
        if etype in ('opened', 'clicked') and email and \
                _table_exists(conn, 'subscribers') and \
                'last_engaged' in _cols(conn, 'subscribers'):
            conn.execute(
                "UPDATE subscribers SET last_engaged = ? WHERE email = ?",
                (_now(), email))
        conn.commit()
    except Exception as e:
        result['error'] = str(e)
        try:
            conn.rollback()
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------
# 5. CC-2 — stamp line injection (footer + under hero)
# ---------------------------------------------------------------------
def inject_stamp_line(html_content, stamp_line):
    """Print the SLV stamp line on the piece: once under the hero
    (right after the first <img>) and once in the footer area (before
    </body>). Idempotent — a piece already carrying the line is
    returned unchanged."""
    if not html_content or not stamp_line or stamp_line in html_content:
        return html_content
    div = ('<div class="slv-stamp" style="font-size:11px;color:#94a3b8;'
           'text-align:center;padding:6px 12px;">%s</div>' % stamp_line)
    out = html_content
    m = re.search(r'<img[^>]*>', out, flags=re.I)
    if m:
        out = out[:m.end()] + div + out[m.end():]
    if '</body>' in out.lower():
        idx = out.lower().rindex('</body>')
        out = out[:idx] + div + out[idx:]
    else:
        out = out + div
    return out


# ---------------------------------------------------------------------
# 7. G-N3 — shared support-intake card guard
# ---------------------------------------------------------------------
def guard_intake_text(conn, email, text, source='support'):
    """Run customer_crm.intake_card_guard for an intake text (subject
    or body). Returns (found_count, redacted_text). The discard event
    is recorded on the customer's CRM timeline when the sender is a
    known subscriber; unknown senders are still redacted before
    storage (the event simply has no customer to attach to). Zero
    digits are ever returned in the redacted text for a Luhn hit."""
    import customer_crm as crm
    if not text:
        return 0, text
    sub_id = None
    if email and _table_exists(conn, 'subscribers'):
        row = conn.execute(
            "SELECT id FROM subscribers WHERE email = ?",
            ((email or '').strip().lower(),)).fetchone()
        sub_id = row[0] if row else None
    if sub_id is not None:
        return crm.intake_card_guard(conn, sub_id, text, source=source)
    found, redacted = crm.scan_for_card_data(text)
    return found, redacted


# ---------------------------------------------------------------------
# 9. Retention — dedicated complaint flag + weekly snapshot
# ---------------------------------------------------------------------
def ensure_complaint_flag(conn, commit=True):
    """The dedicated complaint flag: support_tickets.is_complaint.
    Set at intake (flag_ticket_complaint); retention_stats prefers it
    over the category/escalation proxy whenever the column exists."""
    if _table_exists(conn, 'support_tickets') and \
            'is_complaint' not in _cols(conn, 'support_tickets'):
        conn.execute(
            "ALTER TABLE support_tickets ADD COLUMN"
            " is_complaint INTEGER DEFAULT 0")
        # Backfill from the old proxy so history is not lost.
        conn.execute(
            "UPDATE support_tickets SET is_complaint = 1 WHERE"
            " category = 'complaint' OR escalated = 1")
        if commit:
            conn.commit()
    return _table_exists(conn, 'support_tickets') and \
        'is_complaint' in _cols(conn, 'support_tickets')


def flag_ticket_complaint(conn, ticket_id, commit=True):
    if ensure_complaint_flag(conn, commit=False):
        conn.execute(
            "UPDATE support_tickets SET is_complaint = 1 WHERE id = ?",
            (ticket_id,))
        if commit:
            conn.commit()
        return True
    return False


def ensure_retention_snapshots(conn, commit=True):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS retention_snapshots ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " week_start TEXT NOT NULL, week_end TEXT,"
        " refund_pct REAL, retained_pct REAL, customers INTEGER,"
        " refunds INTEGER, condition TEXT, silent_stayers INTEGER,"
        " digest_line TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,"
        " UNIQUE(week_start))")
    if commit:
        conn.commit()


def take_retention_snapshot(conn, at=None):
    """Freeze this week's retention pair + condition into
    retention_snapshots (the weekly snapshot job's one call)."""
    import retention_stats as rs
    ensure_retention_snapshots(conn, commit=False)
    d = rs.digest(conn, at=at)
    pair = d.get('pair') or {}
    series = d.get('series') or []
    last = series[-1] if series else {}
    cond = d.get('condition')
    if isinstance(cond, dict):
        cond = cond.get('condition')
    cur = conn.execute(
        "INSERT OR REPLACE INTO retention_snapshots (week_start,"
        " week_end, refund_pct, retained_pct, customers, refunds,"
        " condition, silent_stayers, digest_line) VALUES"
        " (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (last.get('week_start') or (at or _now())[:10], None,
         pair.get('refund_pct'), pair.get('retained_pct'),
         pair.get('customers_served'), pair.get('refunds'),
         cond, (d.get('silent_stayers') or {}).get('count'),
         d.get('line')))
    conn.commit()
    return {'snapshot_id': cur.lastrowid, 'line': d.get('line'),
            'condition': cond}


# ---------------------------------------------------------------------
# 10. Issue grading — re-render path for pre-rendered reservoir stock
# ---------------------------------------------------------------------
_IMG_RE = re.compile(r'<img[^>]*>', re.I)
_WORD_RE = re.compile(r'[A-Za-z0-9]+')


def target_photo_count(html_content):
    """James's photo rule: 2-3 photographs per issue scaled to length
    (3 at >=250 words, else 2), clamped 1-3 — the same rule the
    grading build applied to NEW renders."""
    words = len(_WORD_RE.findall(
        re.sub(r'<[^>]+>', ' ', html_content or '')))
    return 3 if words >= 250 else 2


def ensure_photo_rule(html_content, image_pool, topic=''):
    """Bring one pre-rendered piece up to the photo rule by inserting
    pool images after the opening paragraphs. Idempotent: a piece
    already at/above target is returned unchanged. Returns
    (html, added_count)."""
    if not html_content or not image_pool:
        return html_content, 0
    have = len(_IMG_RE.findall(html_content))
    target = target_photo_count(html_content)
    need = target - have
    if need <= 0:
        return html_content, 0
    pool = [p for p in image_pool
            if p and p not in html_content]
    if not pool:
        return html_content, 0
    # Deterministic rotation, same spirit as the engines' md5 pick.
    import hashlib
    start = int(hashlib.md5(
        (topic + html_content[:80]).encode('utf-8', 'ignore')
    ).hexdigest(), 16) % len(pool)
    picks = [pool[(start + i) % len(pool)] for i in range(min(need, len(pool)))]
    tags = ['<p style="text-align:center;"><img src="%s" alt="" '
            'style="max-width:100%%;height:auto;" /></p>' % p
            for p in picks]
    out = html_content
    # First inline photo after the opening paragraph, rest at the end
    # of the narrative — mirroring the engines' placement.
    m = re.search(r'</p>', out, flags=re.I)
    if m and tags:
        out = out[:m.end()] + tags.pop(0) + out[m.end():]
    for t in tags:
        out = out + t
    return out, len(picks)


def rerender_reservoir_stock(conn, image_pool=None, limit=None,
                             dry_run=False):
    """Re-render path for the 1-photo pre-rendered reservoir stock:
    walk UNUSED content_reservoir rows, apply the photo rule, write
    back. Used rows (already served) are never touched. Returns a
    summary dict."""
    if not _table_exists(conn, 'content_reservoir'):
        return {'scanned': 0, 'updated': 0, 'reason': 'no_reservoir'}
    if image_pool is None:
        image_pool = []
        for (html,) in conn.execute(
                "SELECT finished_newsletter FROM content_reservoir"
                " WHERE finished_newsletter IS NOT NULL"):
            for src in re.findall(r'<img[^>]+src="([^"]+)"', html or ''):
                if src not in image_pool:
                    image_pool.append(src)
    q = ("SELECT id, niche_topic, finished_newsletter FROM"
         " content_reservoir WHERE is_used = 0 AND"
         " finished_newsletter IS NOT NULL ORDER BY id ASC")
    rows = conn.execute(q).fetchall()
    if limit:
        rows = rows[:int(limit)]
    updated = 0
    for rid, topic, html in rows:
        new_html, added = ensure_photo_rule(html, image_pool,
                                            topic=topic or '')
        if added and new_html != html:
            updated += 1
            if not dry_run:
                conn.execute(
                    "UPDATE content_reservoir SET finished_newsletter"
                    " = ? WHERE id = ?", (new_html, rid))
    if not dry_run:
        conn.commit()
    return {'scanned': len(rows), 'updated': updated,
            'pool_size': len(image_pool), 'dry_run': bool(dry_run)}
