"""send_integrity.py — Fix-It-All Desk B (2026-12-10): the send-integrity
primitives the Assurance Pass (A-1/A-2/A-4/A-5) found missing in the
deploy tree, in one shared module so app.py, delivery.py, scheduler.py
and celery_app.py all run the SAME implementation (the tree's parallel
copies stay consistent by construction, not by copy-paste).

All functions take a DBAPI sqlite3 connection. No app imports — safe for
standalone scripts and tests alike (same discipline as asset_registry).

  A-1  suppressions table + record/is_suppressed. A Resend hard bounce
       or complaint lands the address on the suppression list AND flips
       the subscriber row to a status the send choke point already
       refuses on (complaint -> 'unsubscribed', bounce -> 'cancelled');
       the choke point ALSO honours the suppressions table directly, so
       a later status write cannot silently resurrect a suppressed
       address.
  A-5  delivery_events timeline + provider_message_id / article_id
       columns on delivery_logs (additive, schema-safe), and the
       provider-id extractor for Resend SDK/HTTP responses.
  A-2  the trial-drip per-send ledger: defensive writer + pre-check that
       work against BOTH subscriber_issues shapes in the tree (db.py's
       simple email/article_id shape and app.py's rich
       subscriber_id/issue_number/subject/content shape — the T360-2
       schema race; columns are inspected before any insert, never
       assumed).
  A-4  book_integrity_ok(): PRAGMA integrity_check on the live book.
"""
import json
import logging
import re

logger = logging.getLogger('silvius.send_integrity')

SUPPRESSION_KINDS = ('bounce', 'complaint')

# Subscriber status a suppression flips the row to — both are statuses
# the delivery choke-point guard (and both beat selection queries)
# already refuse on.
_STATUS_FOR_KIND = {'complaint': 'unsubscribed', 'bounce': 'cancelled'}


def _cols(conn, table):
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    except Exception:
        return []


def ensure_schema(conn):
    """Idempotent, additive-only: suppressions + delivery_events tables
    and the provider_message_id / article_id columns on delivery_logs.
    Safe to call on every send/webhook — a few PRAGMAs and CREATE IF NOT
    EXISTS statements, no existing column or row is touched."""
    conn.execute('''
        CREATE TABLE IF NOT EXISTS suppressions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            kind TEXT,
            provider_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(email, kind)
        )''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS delivery_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            delivery_log_id INTEGER,
            provider_message_id TEXT,
            email TEXT,
            event_type TEXT,
            event_at TEXT,
            detail TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )''')
    # Merge convergence (Desks B+D, 2026-12-10): customer_truth writes
    # the same timeline with provider/occurred_at/raw columns — add any
    # missing ones so either module's CREATE order yields the superset.
    _ev_cols = _cols(conn, 'delivery_events')
    for _c, _t in (('provider', "TEXT DEFAULT 'resend'"),
                   ('occurred_at', 'TEXT'), ('raw', 'TEXT')):
        if _c not in _ev_cols:
            conn.execute(
                f"ALTER TABLE delivery_events ADD COLUMN {_c} {_t}")
    cols = _cols(conn, 'delivery_logs')
    if cols:
        if 'provider_message_id' not in cols:
            conn.execute(
                "ALTER TABLE delivery_logs ADD COLUMN provider_message_id TEXT")
        if 'article_id' not in cols:
            conn.execute(
                "ALTER TABLE delivery_logs ADD COLUMN article_id INTEGER")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_delivery_events_provider "
        "ON delivery_events(provider_message_id)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_delivery_events_log "
        "ON delivery_events(delivery_log_id)")
    conn.commit()


# ---------------------------------------------------------------------
# A-1 — suppressions
# ---------------------------------------------------------------------

def is_suppressed(conn, email):
    """Return the suppression row (dict) for an address, or None.
    Raises on a missing table is the caller's signal — callers in the
    send path ensure_schema() first and fail closed on error."""
    email = (email or '').strip().lower()
    if not email:
        return None
    row = conn.execute(
        "SELECT email, kind, provider_id, created_at FROM suppressions "
        "WHERE email = ? ORDER BY id ASC LIMIT 1", (email,)).fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except Exception:
        return {'email': row[0], 'kind': row[1], 'provider_id': row[2],
                'created_at': row[3]}


def record_suppression(conn, email, kind, provider_id=None):
    """Record a bounce/complaint suppression (idempotent per
    email+kind) and flip the subscriber row to the refused status for
    that kind. Returns {'email', 'kind', 'status_flipped_to'}."""
    email = (email or '').strip().lower()
    kind = (kind or '').strip().lower()
    if kind not in SUPPRESSION_KINDS:
        raise ValueError(f'unknown suppression kind: {kind!r}')
    ensure_schema(conn)
    conn.execute(
        "INSERT OR IGNORE INTO suppressions (email, kind, provider_id) "
        "VALUES (?, ?, ?)", (email, kind, provider_id))
    status = _STATUS_FOR_KIND[kind]
    flipped = None
    try:
        cur = conn.execute(
            "UPDATE subscribers SET status = ? WHERE email = ? "
            "AND COALESCE(status, '') NOT IN ('cancelled', 'unsubscribed')",
            (status, email))
        if cur.rowcount:
            flipped = status
    except Exception as e:
        logger.debug('suppression status flip failed for %s: %s', email, e)
    conn.commit()
    logger.info('[SUPPRESSION] %s recorded for %s (status -> %s)',
                kind, email, flipped or 'already-refused')
    return {'email': email, 'kind': kind, 'status_flipped_to': flipped}


# ---------------------------------------------------------------------
# A-5 — provider linkage + delivery-event timeline
# ---------------------------------------------------------------------

_ID_RE = re.compile(r'"id"\s*:\s*"([^"]+)"')


def extract_provider_message_id(resp):
    """Pull the Resend message id out of an SDK or HTTP response:
    a dict/object with an id, a JSON string, or a JSON response body.
    Returns None when no id is present (e.g. simulated sends)."""
    if resp is None:
        return None
    if isinstance(resp, dict):
        v = resp.get('id')
        return str(v) if v else None
    v = getattr(resp, 'id', None)
    if v:
        return str(v)
    text = str(resp)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and parsed.get('id'):
            return str(parsed['id'])
    except Exception:
        pass
    m = _ID_RE.search(text)
    return m.group(1) if m else None


def record_delivery_event(conn, delivery_log_id, provider_message_id,
                          email, event_type, event_at=None, detail=None):
    """Append one provider event to a delivery's timeline (A-5 tracer
    branch, ported from the lab). An unmatched event is still recorded
    (delivery_log_id NULL) — evidence is never dropped."""
    ensure_schema(conn)
    conn.execute(
        "INSERT INTO delivery_events (delivery_log_id, "
        "provider_message_id, email, event_type, event_at, detail) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (delivery_log_id, provider_message_id,
         (email or '').strip().lower() or None, event_type, event_at,
         detail))
    conn.commit()


def match_delivery_log(conn, provider_message_id):
    """The delivery_logs id a provider id was stamped on, or None."""
    if not provider_message_id:
        return None
    row = conn.execute(
        "SELECT id FROM delivery_logs WHERE provider_message_id = ? "
        "ORDER BY id DESC LIMIT 1", (provider_message_id,)).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------
# A-2 — trial-drip per-send ledger (defensive over the T360-2 race)
# ---------------------------------------------------------------------

def _subscriber_id(conn, email):
    row = conn.execute(
        "SELECT id FROM subscribers WHERE email = ?", (email,)).fetchone()
    return row[0] if row else None


def trial_day_already_sent(conn, email, subject):
    """True when a proven send of this exact trial-day subject already
    exists for this address — checked against the rich ledger
    (subscriber_issues.subject), the simple ledger (via delivery_logs),
    and delivery_logs itself, whichever shapes the live book carries.
    The Celery drip's three enqueuers converge on this one check."""
    email = (email or '').strip().lower()
    if not email or not subject:
        return False
    cols = _cols(conn, 'subscriber_issues')
    if 'subject' in cols and 'subscriber_id' in cols:
        sid = _subscriber_id(conn, email)
        if sid is not None:
            row = conn.execute(
                "SELECT 1 FROM subscriber_issues WHERE subscriber_id = ? "
                "AND subject = ? AND COALESCE(status, 'sent') = 'sent' "
                "LIMIT 1", (sid, subject)).fetchone()
            if row:
                return True
    try:
        row = conn.execute(
            "SELECT 1 FROM delivery_logs WHERE target_email = ? "
            "AND subject = ? AND status IN ('sent', 'simulated') LIMIT 1",
            (email, subject)).fetchone()
        if row:
            return True
    except Exception:
        pass
    return False


def write_trial_ledger(conn, email, subject, content, article_id=None):
    """Write the per-send subscriber_issues row for a proven trial-drip
    send, in whichever shape the live book carries (T360-2 race):

      rich  (subscriber_id/issue_number/subject/content): the same shape
            the daily beat writes — next issue_number for the
            subscriber, so the 09:30 safety net's MAX(issue_number)
            guard finally reads rows the drip itself wrote.
      simple (email/article_id/sent_at): the db.py shape.

    Columns are inspected first; only columns that exist are written,
    and NOT NULL columns of the detected shape are always filled.
    Returns True when a row was written."""
    email = (email or '').strip().lower()
    cols = _cols(conn, 'subscriber_issues')
    if not cols:
        return False
    if 'subscriber_id' in cols and 'issue_number' in cols:
        sid = _subscriber_id(conn, email)
        if sid is None and 'email' not in cols:
            return False
        if sid is not None:
            values = {
                'subscriber_id': sid,
                'issue_number': None,  # filled below (MAX+1, beat's shape)
                'subject': subject,
                'content': (content or '')[:10000],
                'sent_at': None,       # CURRENT_TIMESTAMP literal below
                'status': 'sent',
                # Canonical merged shape (Desks B+D) also carries the
                # simple columns — fill them when present so readers
                # of either shape see the row whole.
                'email': email,
                'article_id': article_id,
            }
            row = conn.execute(
                "SELECT COALESCE(MAX(issue_number), 0) + 1 FROM "
                "subscriber_issues WHERE subscriber_id = ?", (sid,)).fetchone()
            values['issue_number'] = int(row[0]) if row else 1
            use = [c for c in values if c in cols]
            sql = ("INSERT INTO subscriber_issues (" + ", ".join(use) +
                   ") VALUES (" +
                   ", ".join('CURRENT_TIMESTAMP' if c == 'sent_at' else '?'
                             for c in use) + ")")
            params = tuple(values[c] for c in use if c != 'sent_at')
            conn.execute(sql, params)
            conn.commit()
            return True
    if 'email' in cols:
        values = {'email': email, 'article_id': article_id}
        use = [c for c in values if c in cols]
        sql = ("INSERT INTO subscriber_issues (" + ", ".join(use) +
               (", sent_at" if 'sent_at' in cols else "") + ") VALUES (" +
               ", ".join('?' for _ in use) +
               (", CURRENT_TIMESTAMP" if 'sent_at' in cols else "") + ")")
        conn.execute(sql, tuple(values[c] for c in use))
        conn.commit()
        return True
    return False


# ---------------------------------------------------------------------
# A-4 — pre-send book-integrity gate
# ---------------------------------------------------------------------

def book_integrity_ok(conn):
    """(ok, detail): PRAGMA integrity_check on the live book.
    Fail-closed: any exception or non-'ok' row is NOT ok."""
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        vals = [str(r[0]).strip().lower() for r in rows]
        if vals == ['ok']:
            return True, 'ok'
        return False, '; '.join(vals)[:400] or 'no result'
    except Exception as e:
        return False, f'integrity_check error: {e}'
