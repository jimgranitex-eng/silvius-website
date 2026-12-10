#!/usr/bin/env python3
"""Customer numbering + retention CRM — James's Numbering + CRM Synchrony
order (2026-12-10 01:06 ET).

THE LAW THIS IMPLEMENTS
  * Everything carries numbers: the written content, the image itself,
    the entire piece — issue number · date · time · the customer ·
    customer number/ID · the transaction it relates to · release
    timestamps.
  * A synchrony system inside an internal customer-retention CRM: a
    customer who signs up on the 1st has a 30-day cycle; a recharge
    (his example: $10) is recorded and managed in the database — the
    payment FACT (paid, figure, date) and the history, NEVER card data.
  * Square is the CRM for the credit card and major CRM information.
    Card details that arrive by phone or email move to Square and are
    DISCARDED house-side (see scan_for_card_data / intake_card_guard).

WHAT ALREADY EXISTED (inventory, NUMBERING-CRM-DESIGN-2026-12-10.md):
asset_registry.py (SLV-A-###### piece/asset IDs + forensic scans +
delivery records), support_fleet.py (#SIL-### tickets, #SIL-REF-####
refunds), revenue_ledger (the D1 payment-fact ledger: subscriber_id,
amount, status, transaction_id — no card data), the Receipt Window
(SLV-RC-####) and the Square Bridge (SLV-BR-####).

WHAT THIS MODULE ADDS (the missing pieces):
  1. CUSTOMER NUMBER — subscribers.customer_no, 'SLV-C-000001',
     sequential, never reused, assigned once and stable for life.
  2. PIECE-ISSUE REGISTRY — piece_issues: one GLOBAL issue number per
     released piece (SLV-ISSUE-0001), bound to its asset ID, with the
     release timestamp and recipient count. (subscriber_issues.issue_
     number is a PER-SUBSCRIBER sequence — two customers' "Issue No. 5"
     need not be the same piece; this registry is the piece's own
     number, shared by every recipient.)
  3. CYCLE TRACKING — customer_cycles: cycle 1 opens at signup
     (start -> due = start + 30 days); a recorded recharge closes the
     open cycle as 'renewed' and opens the next. The billing webhook
     previously wrote the payment fact but advanced nothing.
  4. RETENTION TIMELINE — customer_events: one append-only history per
     customer (signup · payment facts · issues served · tickets ·
     touches · cycle turns · card-data discards), the internal CRM of
     record. History reads via customer_history().
  5. CARD GUARD — Luhn-checked PAN detection for inbound phone/email
     text: digits are redacted before anything is stored, and the
     discard itself is recorded as an event carrying NO digits.

All functions take a DBAPI connection (sqlite3), same discipline as
asset_registry.py — no app imports, safe for standalone scripts.
Timestamps are ISO-8601 UTC unless a caller passes its own.
"""

import re
import sqlite3
from datetime import datetime, timedelta, timezone

CYCLE_DAYS = 30

_TABLES = [
    """CREATE TABLE IF NOT EXISTS crm_counters (
        name TEXT PRIMARY KEY,
        value INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS piece_issues (
        issue_no INTEGER PRIMARY KEY,
        asset_id TEXT,
        subject TEXT,
        released_at TEXT,
        release_channel TEXT DEFAULT 'email',
        recipient_count INTEGER DEFAULT 0,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(asset_id)
    )""",
    """CREATE TABLE IF NOT EXISTS customer_cycles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subscriber_id INTEGER NOT NULL,
        customer_no TEXT,
        cycle_no INTEGER NOT NULL,
        cycle_start TEXT NOT NULL,
        cycle_due TEXT NOT NULL,
        plan TEXT,
        status TEXT DEFAULT 'open',
        closed_at TEXT,
        closing_tx TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(subscriber_id, cycle_no)
    )""",
    """CREATE TABLE IF NOT EXISTS customer_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subscriber_id INTEGER,
        customer_no TEXT,
        event_type TEXT NOT NULL,
        ref TEXT,
        amount REAL,
        currency TEXT DEFAULT 'USD',
        note TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
]

_ALTERS = [
    "ALTER TABLE subscribers ADD COLUMN customer_no TEXT",
    "ALTER TABLE revenue_ledger ADD COLUMN cycle_no INTEGER",
]


def _now_iso(at=None):
    if at is not None:
        return at
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def ensure_tables(conn):
    """Create this module's tables + additive columns. Idempotent."""
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    for alter in _ALTERS:
        try:
            cur.execute(alter)
        except sqlite3.OperationalError:
            pass  # column already exists
    conn.commit()


def _next_seq(conn, name):
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO crm_counters (name, value) VALUES (?, 1) "
        "ON CONFLICT(name) DO UPDATE SET value = value + 1", (name,))
    row = cur.execute(
        "SELECT value FROM crm_counters WHERE name = ?", (name,)).fetchone()
    return int(row[0])


# ---------------------------------------------------------------------
# 1. Customer number
# ---------------------------------------------------------------------

def format_customer_no(seq):
    return f'SLV-C-{int(seq):06d}'


def assign_customer_no(conn, subscriber_id):
    """Return the subscriber's house customer number, assigning one if
    they don't have it yet. Idempotent — a customer keeps their number
    for life; numbers are never reused."""
    ensure_tables(conn)
    cur = conn.cursor()
    row = cur.execute(
        "SELECT customer_no FROM subscribers WHERE id = ?",
        (subscriber_id,)).fetchone()
    if row is None:
        raise ValueError(f'no subscriber with id {subscriber_id}')
    if row[0]:
        return row[0]
    customer_no = format_customer_no(_next_seq(conn, 'customer_no'))
    cur.execute(
        "UPDATE subscribers SET customer_no = ? WHERE id = ?",
        (customer_no, subscriber_id))
    conn.commit()
    return customer_no


def backfill_customer_numbers(conn):
    """Assign numbers to every subscriber who lacks one, in id order.
    Returns how many were assigned."""
    ensure_tables(conn)
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM subscribers WHERE customer_no IS NULL "
        "OR customer_no = '' ORDER BY id ASC").fetchall()]
    for sid in ids:
        assign_customer_no(conn, sid)
    return len(ids)


# ---------------------------------------------------------------------
# 2. Piece-issue registry (the piece's own global number)
# ---------------------------------------------------------------------

def format_issue_no(issue_no):
    return f'SLV-ISSUE-{int(issue_no):04d}'


def register_piece_issue(conn, asset_id, subject=None, released_at=None,
                         release_channel='email'):
    """Find-or-create the global issue record for a released piece,
    keyed by its asset ID. The release timestamp is the FIRST release;
    re-sends of the same asset keep the original stamp. Returns the
    issue record as a dict."""
    ensure_tables(conn)
    cur = conn.cursor()
    row = cur.execute(
        "SELECT issue_no, asset_id, subject, released_at, release_channel,"
        " recipient_count FROM piece_issues WHERE asset_id = ?",
        (asset_id,)).fetchone()
    if row:
        return {'issue_no': row[0], 'asset_id': row[1], 'subject': row[2],
                'released_at': row[3], 'release_channel': row[4],
                'recipient_count': row[5], 'created': False}
    issue_no = _next_seq(conn, 'piece_issue')
    cur.execute(
        "INSERT INTO piece_issues (issue_no, asset_id, subject, released_at,"
        " release_channel) VALUES (?, ?, ?, ?, ?)",
        (issue_no, asset_id, subject, _now_iso(released_at), release_channel))
    conn.commit()
    return {'issue_no': issue_no, 'asset_id': asset_id, 'subject': subject,
            'released_at': _now_iso(released_at),
            'release_channel': release_channel, 'recipient_count': 0,
            'created': True}


def note_piece_recipient(conn, asset_id):
    """Count one more served recipient against a registered piece."""
    cur = conn.cursor()
    cur.execute(
        "UPDATE piece_issues SET recipient_count = recipient_count + 1 "
        "WHERE asset_id = ?", (asset_id,))
    conn.commit()


def piece_stamp(conn, asset_id, subscriber_id=None, at=None):
    """The full number block for one delivery of one piece — every
    element of James's list that exists at send time. Print it on the
    piece (footer line via render_stamp_line)."""
    issue = register_piece_issue(conn, asset_id, released_at=at)
    stamp = {
        'issue_no': format_issue_no(issue['issue_no']),
        'asset_id': asset_id,
        'released_at': issue['released_at'],
        'date': issue['released_at'][:10],
        'time': issue['released_at'][11:19],
        'customer_no': None,
        'transaction_id': None,
    }
    if subscriber_id is not None:
        stamp['customer_no'] = assign_customer_no(conn, subscriber_id)
    return stamp


def render_stamp_line(stamp):
    """One printable line carrying the piece's numbers, for the footer
    of the written piece (the image's number rides the same line under
    the hero, and in the asset record itself)."""
    parts = [f"Issue {stamp['issue_no']}", f"Asset {stamp['asset_id']}"]
    if stamp.get('customer_no'):
        parts.append(f"Customer {stamp['customer_no']}")
    if stamp.get('transaction_id'):
        parts.append(f"Transaction {stamp['transaction_id']}")
    parts.append(f"Released {stamp['date']} {stamp['time']} UTC")
    return ' · '.join(parts)


# ---------------------------------------------------------------------
# 3 + 4. Cycles + the retention timeline
# ---------------------------------------------------------------------

def record_event(conn, subscriber_id, event_type, ref=None, amount=None,
                 currency='USD', note=None, at=None):
    """Append one row to the customer's retention history. The note is
    card-guarded before it is stored — a note can never smuggle digits
    into the CRM."""
    ensure_tables(conn)
    customer_no = None
    if subscriber_id is not None:
        row = conn.execute(
            "SELECT customer_no FROM subscribers WHERE id = ?",
            (subscriber_id,)).fetchone()
        customer_no = row[0] if row else None
    if note:
        _, note = scan_for_card_data(note)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO customer_events (subscriber_id, customer_no, event_type,"
        " ref, amount, currency, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (subscriber_id, customer_no, event_type, ref, amount, currency,
         note, _now_iso(at)))
    conn.commit()
    return cur.lastrowid


def open_cycle(conn, subscriber_id, start_at=None, plan=None,
               cycle_days=CYCLE_DAYS):
    """Open the customer's next 30-day cycle (cycle 1 at signup).
    Returns the cycle record. Idempotent per (subscriber, cycle_no):
    an already-open cycle is returned unchanged."""
    ensure_tables(conn)
    customer_no = assign_customer_no(conn, subscriber_id)
    cur = conn.cursor()
    row = cur.execute(
        "SELECT id, cycle_no, cycle_start, cycle_due, status FROM"
        " customer_cycles WHERE subscriber_id = ? AND status = 'open'"
        " ORDER BY cycle_no DESC LIMIT 1", (subscriber_id,)).fetchone()
    if row:
        return {'id': row[0], 'cycle_no': row[1], 'cycle_start': row[2],
                'cycle_due': row[3], 'status': row[4], 'created': False}
    last = cur.execute(
        "SELECT COALESCE(MAX(cycle_no), 0) FROM customer_cycles"
        " WHERE subscriber_id = ?", (subscriber_id,)).fetchone()[0]
    cycle_no = int(last) + 1
    start = _now_iso(start_at)
    start_dt = datetime.strptime(start[:19], '%Y-%m-%dT%H:%M:%S')
    due = (start_dt + timedelta(days=cycle_days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    cur.execute(
        "INSERT INTO customer_cycles (subscriber_id, customer_no, cycle_no,"
        " cycle_start, cycle_due, plan) VALUES (?, ?, ?, ?, ?, ?)",
        (subscriber_id, customer_no, cycle_no, start, due, plan))
    conn.commit()
    record_event(conn, subscriber_id, 'cycle_opened',
                 ref=f'cycle-{cycle_no}', note=f'due {due}', at=start)
    return {'id': cur.lastrowid, 'cycle_no': cycle_no, 'cycle_start': start,
            'cycle_due': due, 'status': 'open', 'created': True}


def record_recharge(conn, subscriber_id, amount, tx_id, at=None,
                    currency='USD', plan=None):
    """Record a recharge (renewal payment FACT — amount + tx + date,
    never card data) and turn the cycle: the open cycle closes as
    'renewed' under this transaction, the next 30-day cycle opens, the
    payment fact lands on the retention timeline, and the revenue
    ledger row for this transaction is stamped with the cycle it paid
    for. This is the synchrony beat James ordered: signup on the 1st
    -> 30 days -> recharge recorded, figure + date + history."""
    ensure_tables(conn)
    at = _now_iso(at)
    current = open_cycle(conn, subscriber_id, start_at=at, plan=plan)
    cur = conn.cursor()
    cur.execute(
        "UPDATE customer_cycles SET status = 'renewed', closed_at = ?,"
        " closing_tx = ? WHERE id = ?",
        (at, tx_id, current['id']))
    try:
        cur.execute(
            "UPDATE revenue_ledger SET cycle_no = ? WHERE transaction_id = ?",
            (current['cycle_no'], tx_id))
    except sqlite3.OperationalError:
        pass  # ledger table absent in a bare test DB — linkage is additive
    conn.commit()
    record_event(conn, subscriber_id, 'payment_fact', ref=tx_id,
                 amount=amount, currency=currency,
                 note=f"cycle {current['cycle_no']} renewed", at=at)
    nxt = open_cycle(conn, subscriber_id, start_at=at, plan=plan)
    return {'paid_cycle': current['cycle_no'], 'closing_tx': tx_id,
            'amount': amount, 'next_cycle': nxt['cycle_no'],
            'next_due': nxt['cycle_due']}


def customer_history(conn, subscriber_id):
    """The retention CRM read: the customer, their cycles, and their
    full event history (payment facts + touches), oldest first. This
    is what a human or the maze operator reads to handle the customer
    'as close as we can' — facts and history, no card data (none is
    ever stored)."""
    ensure_tables(conn)
    sub = conn.execute(
        "SELECT id, email, customer_no, plan, status, join_date,"
        " square_customer_id FROM subscribers WHERE id = ?",
        (subscriber_id,)).fetchone()
    if sub is None:
        return None
    cycles = [dict(zip(
        ('cycle_no', 'cycle_start', 'cycle_due', 'status', 'closing_tx'),
        r)) for r in conn.execute(
        "SELECT cycle_no, cycle_start, cycle_due, status, closing_tx FROM"
        " customer_cycles WHERE subscriber_id = ? ORDER BY cycle_no",
        (subscriber_id,)).fetchall()]
    events = [dict(zip(
        ('event_type', 'ref', 'amount', 'currency', 'note', 'created_at'),
        r)) for r in conn.execute(
        "SELECT event_type, ref, amount, currency, note, created_at FROM"
        " customer_events WHERE subscriber_id = ? ORDER BY id",
        (subscriber_id,)).fetchall()]
    history = {'subscriber_id': sub[0], 'email': sub[1],
               'customer_no': sub[2], 'plan': sub[3], 'status': sub[4],
               'join_date': sub[5], 'square_customer_id': sub[6],
               'cycles': cycles, 'events': events}
    # The preference profile (per-issue grading, James's order
    # 2026-12-10 01:52 ET) rides the retention record: how this
    # customer likes his letter written, his photos, his length —
    # computed from his own grades by issue_grading.py. Best-effort:
    # a customer who never graded simply has no profile key.
    try:
        import issue_grading as _ig
        profile = _ig.stored_profile(conn, subscriber_id)
        if profile:
            history['preference_profile'] = profile
    except Exception:
        pass
    return history


# ---------------------------------------------------------------------
# 5. Card guard — phone/email card data moves to Square, then discard
# ---------------------------------------------------------------------

_CANDIDATE_RE = re.compile(r'(?:\d[ -]?){12,18}\d')


def _luhn_ok(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def scan_for_card_data(text):
    """Detect payment-card numbers (13–19 digits passing Luhn) in
    inbound text. Returns (found_count, redacted_text). Anything that
    is not a Luhn-valid card number is left untouched."""
    if not text:
        return 0, text
    found = 0

    def _sub(m):
        nonlocal found
        digits = re.sub(r'\D', '', m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            found += 1
            return '[CARD NUMBER REMOVED — moved to Square, discarded here]'
        return m.group(0)

    redacted = _CANDIDATE_RE.sub(_sub, text)
    return found, redacted


def intake_card_guard(conn, subscriber_id, text, source='email'):
    """The phone/email card path, house side: scan inbound text; if a
    card number arrived, record the DISCARD as a CRM event (no digits —
    only the fact, the source, and the action), and return the redacted
    text for storage. The number itself is never written anywhere:
    the customer is directed to Square (hosted page / Square's own
    flow), which is the card CRM of record."""
    found, redacted = scan_for_card_data(text)
    if found:
        record_event(
            conn, subscriber_id, 'card_data_discarded',
            note=f'{found} card number(s) received via {source}; '
                 f'directed to Square; digits discarded, never stored')
    return found, redacted
