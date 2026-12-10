#!/usr/bin/env python3
"""Dunning loop — automated failed-payment recovery (Fix-It-All Desk A,
James's "Fix it all" order 2026-12-10 08:18 ET; scenarios 2.1/2.2 in
HUMAN-STEP-IN-SCENARIOS-2026-12-10.md; probable failures P-01/P-02).

THE HOLE THIS FILLS
  The webhook legs (blueprints/billing.py Square, blueprints/
  bridge_rail.py Stripe-bridge) mark a failed payment 'past_due' —
  proven. Until this module, NOTHING followed up: no email, no
  reminder, no ticket. The customer sat in silence and churned
  (T360-7). This module is the follow-up.

THE SEQUENCE (per failed payment, one case)
  step 'immediate'  at failure        — the S04 UPDATE WALK as email:
                                        where things stand, the
                                        no-blame line, the Square
                                        self-serve card-update path,
                                        the grace deadline read from
                                        the record.
  step 'day3'       failure + 3 days  — spaced reminder.
  step 'day7'       failure + 7 days  — final reminder, naming the
                                        grace deadline + the S04
                                        lapse line.
  escalation        at the grace deadline (default failure + 10
                    days), ONLY if the case is still unresolved —
                    a pre-filled billing ticket (#SIL-BIL-#### from
                    the fleet series) for the Hydra billing desk.
                    Escalation never happens before the sequence
                    exhausts, and never for a resolved case.

RESOLUTION
  A later successful payment for the same subscriber resolves the
  case (resolve_for_subscriber, called from the webhook success
  branches, and swept by run_due against subscribers.status).
  No further sends, no escalation.

GUARDRAILS, IN CODE (the refund-rail pattern)
  * execution_enabled() reads DUNNING_EXECUTION_ENABLED (default
    OFF). With the flag off, every send is recorded as a SIMULATED
    send (mode='simulated', status='simulated') and no mailer is
    ever invoked — the full state machine, scheduling and ticket
    escalation run and are testable inert.
  * With the flag on, a mailer callable is REQUIRED; run_due raises
    RailInertError rather than pretending to send without one.
    The production mailer (get_mailer) wraps delivery.py's
    delivery_agent_send — the existing lifecycle-mail machinery.
  * Idempotency: one ACTIVE case per (subscriber, payment); each
    step sends at most once per case (dunning_sends UNIQUE
    case+step, and the send carries a stable idempotency key).
  * No card data is ever asked for, received, or stored (S04 rail:
    "I never take card numbers"). Copy never blames the customer
    for a decline (S04 NO-BLAME RULE).
  * The card-update URL is configuration, never invented:
    SQUARE_CARD_UPDATE_URL in the environment; until James's Square
    self-serve link is provisioned there, the copy points at the
    account billing page on silvius.world (CARD_UPDATE_FALLBACK).

All functions take a DBAPI connection (sqlite3), same discipline as
refund_queue.py / customer_crm.py — no app imports. Timestamps are
ISO-8601 UTC ('...Z') unless a caller passes its own.
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone

# step name -> days after failure
STEPS = (('immediate', 0), ('day3', 3), ('day7', 7))
STEP_DAYS = dict(STEPS)
GRACE_DAYS = 10            # escalation at failure + GRACE_DAYS
PRE_EXPIRY_LEAD_DAYS = 5   # 2.2: notice days before the recharge

CARD_UPDATE_FALLBACK = 'https://silvius.world/account/billing'

CASE_STATES = ('active', 'escalated', 'resolved', 'lapsed')

_TABLES = [
    """CREATE TABLE IF NOT EXISTS support_ticket_counters (
        queue TEXT PRIMARY KEY,
        last_seq INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS dunning_cases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subscriber_id INTEGER,
        email TEXT,
        customer_no TEXT,
        payment_id TEXT,
        event_id TEXT,
        source TEXT NOT NULL DEFAULT 'square',
        state TEXT NOT NULL DEFAULT 'active',
        failed_at TEXT NOT NULL,
        grace_deadline TEXT,
        escalate_at TEXT,
        ticket_id INTEGER,
        ticket_ref TEXT,
        resolved_at TEXT,
        resolution TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS dunning_sends (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id INTEGER,
        kind TEXT NOT NULL,
        subscriber_id INTEGER,
        email TEXT,
        subject TEXT,
        body TEXT,
        idempotency_key TEXT,
        mode TEXT NOT NULL DEFAULT 'simulated',
        status TEXT NOT NULL DEFAULT 'simulated',
        scheduled_at TEXT,
        sent_at TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(case_id, kind)
    )""",
]


def ensure_tables(conn):
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    conn.commit()


def _now_iso(at=None):
    if at:
        return at if isinstance(at, str) else at.isoformat()
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse(ts):
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    s = str(ts).strip().replace(' ', 'T')
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _plus_days(ts, days):
    d = _parse(ts)
    return (d + timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


def execution_enabled():
    """The switch-on flag. Default OFF: sends are simulated and no
    mailer is invoked. Turning dunning live is a separate, deliberate
    act — DUNNING_EXECUTION_ENABLED=1 in the service environment."""
    return os.environ.get('DUNNING_EXECUTION_ENABLED', '').strip().lower() \
        in ('1', 'true', 'on', 'yes')


class RailInertError(RuntimeError):
    """Raised when a live send is attempted with no mailer wired."""


def card_update_url():
    return (os.environ.get('SQUARE_CARD_UPDATE_URL') or '').strip() \
        or CARD_UPDATE_FALLBACK


# ---------------------------------------------------------------------
# Copy — the S04 maze script as email (maze-scripts/EN/S04-failed-card.md)
# ---------------------------------------------------------------------

def _grace_human(case):
    d = _parse(case['grace_deadline'])
    return d.strftime('%B %d, %Y') if d else 'the date in your account'


def render_message(kind, case):
    """(subject, body) for one dunning step. Copy source: S04 —
    DECLINED BRANCH (where things stand + grace date), NO-BLAME RULE,
    UPDATE WALK (Square link, never card numbers by any channel),
    GO EXIT lapse line on the final reminder."""
    url = card_update_url()
    grace = _grace_human(case)
    if kind == 'pre_expiry':
        return (
            'Your Silvius card expires soon — update it in one minute',
            "Hello,\n\n"
            "A quick heads-up before your next Silvius charge: the card "
            "on file for your subscription reaches its expiry this "
            "month. Updating it now means nothing is interrupted.\n\n"
            f"Update your card on Square's secure page here: {url}\n\n"
            "Same rule as signup: we never take card numbers by email "
            "or phone — the update happens only on Square's page.\n\n"
            "New card on file, nothing else changes.\n\n— Silvius World")
    if kind == 'immediate':
        return (
            'Your last Silvius charge didn\'t go through — here\'s the '
            'two-minute fix',
            "Hello,\n\n"
            "Here's exactly where things stand: your last Silvius "
            "charge didn't go through, so your account is marked past "
            f"due — but you're still receiving everything, and you "
            f"have until {grace} to update the card. Nothing is "
            "cancelled today.\n\n"
            "Banks decline cards for lots of reasons — expiry, a new "
            "card, a bank check. The fix is the same either way.\n\n"
            f"Update your card on Square's secure page here: {url}\n\n"
            "We never take card numbers by email or phone — the update "
            "happens only on Square's page. Once it confirms, your "
            "account goes straight back to paid.\n\n— Silvius World")
    if kind == 'day3':
        return (
            'A quick reminder: your Silvius card still needs an update',
            "Hello,\n\n"
            "Just a reminder that your last Silvius charge didn't go "
            f"through. Your issues are still arriving, and you have "
            f"until {grace} to update the card on file.\n\n"
            f"Update your card on Square's secure page here: {url}\n\n"
            "It takes about two minutes, and we never take card "
            "numbers by email or phone.\n\n— Silvius World")
    if kind == 'day7':
        return (
            f'After {grace} your Silvius issues pause — one link fixes it',
            "Hello,\n\n"
            "This is the last reminder before your grace period ends. "
            f"After {grace} your issues pause. Coming back later is "
            "one link — no penalty, no new signup — but updating now "
            "means nothing is missed.\n\n"
            f"Update your card on Square's secure page here: {url}\n\n"
            "We never take card numbers by email or phone — the update "
            "happens only on Square's page.\n\n— Silvius World")
    raise ValueError(f'unknown dunning kind: {kind}')


# ---------------------------------------------------------------------
# Intake — a failed payment opens (or reuses) one active case
# ---------------------------------------------------------------------

_CASE_COLS = ('id', 'subscriber_id', 'email', 'customer_no', 'payment_id',
              'event_id', 'source', 'state', 'failed_at', 'grace_deadline',
              'escalate_at', 'ticket_id', 'ticket_ref', 'resolved_at',
              'resolution')


def _case_dict(row):
    return dict(zip(_CASE_COLS, row)) if row else None


def get_case(conn, case_id):
    ensure_tables(conn)
    row = conn.execute(
        "SELECT id, subscriber_id, email, customer_no, payment_id,"
        " event_id, source, state, failed_at, grace_deadline,"
        " escalate_at, ticket_id, ticket_ref, resolved_at, resolution"
        " FROM dunning_cases WHERE id = ?", (case_id,)).fetchone()
    return _case_dict(row)


def start_case(conn, email=None, subscriber_id=None, payment_id=None,
               event_id=None, source='square', failed_at=None, at=None):
    """Open the dunning case for one failed payment. Idempotent: an
    ACTIVE/ESCALATED case already open for the same subscriber (or
    email) + payment is returned, never duplicated — a retried
    webhook cannot restart the sequence."""
    ensure_tables(conn)
    failed_at = _now_iso(failed_at or at)
    cur = conn.cursor()
    existing = None
    if payment_id:
        existing = cur.execute(
            "SELECT id FROM dunning_cases WHERE payment_id = ?"
            " AND state IN ('active', 'escalated')",
            (payment_id,)).fetchone()
    if existing is None and (subscriber_id is not None or email):
        q = ("SELECT id FROM dunning_cases WHERE state IN"
             " ('active', 'escalated') AND (")
        params = []
        if subscriber_id is not None:
            q += " subscriber_id = ?"
            params.append(subscriber_id)
        if email:
            q += (" OR " if subscriber_id is not None else "") + " email = ?"
            params.append(email.strip().lower())
        q += ") ORDER BY id LIMIT 1"
        existing = cur.execute(q, tuple(params)).fetchone()
    if existing is not None:
        return get_case(conn, existing[0])

    customer_no = None
    if subscriber_id is not None:
        try:
            import customer_crm as crm
            crm.ensure_tables(conn)
            customer_no = crm.assign_customer_no(conn, subscriber_id)
        except Exception:
            customer_no = None
    grace = _plus_days(failed_at, GRACE_DAYS)
    cur.execute(
        "INSERT INTO dunning_cases (subscriber_id, email, customer_no,"
        " payment_id, event_id, source, state, failed_at,"
        " grace_deadline, escalate_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
        (subscriber_id, (email or '').strip().lower() or None, customer_no,
         payment_id, event_id, source, failed_at, grace, grace,
         _now_iso(at)))
    conn.commit()
    case = get_case(conn, cur.lastrowid)
    if subscriber_id is not None:
        try:
            import customer_crm as crm
            crm.record_event(
                conn, subscriber_id, 'payment_failed_dunning_opened',
                ref=payment_id, note='dunning sequence opened '
                f"(grace until {case['grace_deadline']})", at=failed_at)
        except Exception:
            pass
    return case


def resolve_case(conn, case_id, resolution='payment_succeeded', at=None):
    """Close a case: no further sends, no escalation. Idempotent."""
    ensure_tables(conn)
    case = get_case(conn, case_id)
    if case is None or case['state'] in ('resolved', 'lapsed'):
        return case
    conn.execute(
        "UPDATE dunning_cases SET state = 'resolved', resolved_at = ?,"
        " resolution = ?, updated_at = ? WHERE id = ?",
        (_now_iso(at), resolution, _now_iso(at), case_id))
    conn.commit()
    if case['subscriber_id'] is not None:
        try:
            import customer_crm as crm
            crm.record_event(
                conn, case['subscriber_id'], 'dunning_resolved',
                ref=case['payment_id'], note=resolution, at=at)
        except Exception:
            pass
    return get_case(conn, case_id)


def resolve_for_subscriber(conn, subscriber_id=None, email=None, at=None):
    """Resolve every open case for a subscriber — called from the
    webhook success branches the moment a payment lands."""
    ensure_tables(conn)
    rows = conn.execute(
        "SELECT id FROM dunning_cases WHERE state IN ('active',"
        " 'escalated') AND (subscriber_id = ? OR email = ?)",
        (subscriber_id, (email or '').strip().lower() or None)).fetchall()
    return [resolve_case(conn, r[0], at=at) for r in rows]


# ---------------------------------------------------------------------
# Sends — recorded always; live only through a mailer + the flag
# ---------------------------------------------------------------------

def get_mailer():
    """The production mailer, or None while execution is inert.
    Wraps delivery.py's delivery_agent_send (the lifecycle-mail
    machinery) — imported lazily so this module stays app-free."""
    if not execution_enabled():
        return None

    def _send(email, subject, body):
        from delivery import delivery_agent_send
        html = '<br>\n'.join(
            f'<p>{p}</p>' for p in body.split('\n\n'))
        return bool(delivery_agent_send(email, subject, html))
    return _send


def _record_send(conn, case, kind, scheduled_at, now, mailer):
    subject, body = render_message(kind, case)
    live = execution_enabled()
    if live and mailer is None:
        raise RailInertError(
            'DUNNING_EXECUTION_ENABLED is on but no mailer is wired')
    idem = f"dunning-case{case['id']}-{kind}"
    status = 'simulated'
    mode = 'simulated'
    if live:
        if not mailer(case['email'], subject, body):
            status, mode = 'failed', 'live'
        else:
            status, mode = 'sent', 'live'
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO dunning_sends (case_id, kind,"
        " subscriber_id, email, subject, body, idempotency_key, mode,"
        " status, scheduled_at, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
        " ?, ?, ?, ?)",
        (case['id'], kind, case['subscriber_id'], case['email'],
         subject, body, idem, mode, status, scheduled_at,
         _now_iso(now) if status != 'failed' else None))
    conn.commit()
    row = conn.execute(
        "SELECT id, case_id, kind, mode, status, scheduled_at, sent_at"
        " FROM dunning_sends WHERE case_id = ? AND kind = ?",
        (case['id'], kind)).fetchone()
    return dict(zip(('id', 'case_id', 'kind', 'mode', 'status',
                     'scheduled_at', 'sent_at'), row)) if row else None


def list_sends(conn, case_id=None):
    ensure_tables(conn)
    q = ("SELECT id, case_id, kind, mode, status, scheduled_at, sent_at"
         " FROM dunning_sends")
    params = ()
    if case_id is not None:
        q += " WHERE case_id = ?"
        params = (case_id,)
    q += " ORDER BY id"
    rows = conn.execute(q, params).fetchall()
    return [dict(zip(('id', 'case_id', 'kind', 'mode', 'status',
                       'scheduled_at', 'sent_at'), r)) for r in rows]


# ---------------------------------------------------------------------
# Escalation — ONLY after the sequence exhausts (the grace deadline)
# ---------------------------------------------------------------------

def _alloc_bil_seq(conn):
    cur = conn.cursor()
    row = cur.execute(
        "SELECT last_seq FROM support_ticket_counters WHERE queue = 'BIL'"
    ).fetchone()
    seq = (int(row[0]) + 1) if row else 1
    cur.execute(
        "INSERT OR REPLACE INTO support_ticket_counters (queue, last_seq)"
        " VALUES ('BIL', ?)", (seq,))
    conn.commit()
    return seq


def _open_billing_ticket(conn, case, at=None):
    """Pre-filled billing ticket for the Hydra desk, in the fleet's
    #SIL-BIL-#### series. Column-probed: this tree's support_tickets
    carries the fleet's additive columns; a bare book gets the base
    columns only. Returns (ticket_id, ticket_ref)."""
    ensure_tables(conn)
    ref = f"#SIL-BIL-{_alloc_bil_seq(conn):04d}"
    subject = (f"Dunning exhausted — {case['email'] or 'subscriber'} "
               f"past due since {case['failed_at']}")
    body = (
        f"Dunning sequence exhausted for {case['email'] or '(no email)'}"
        f" (customer {case['customer_no'] or '—'}, payment"
        f" {case['payment_id'] or '—'}, source {case['source']}). "
        f"Steps sent: immediate / day-3 / day-7 with the Square"
        f" self-serve card-update path. Grace deadline"
        f" {case['grace_deadline']} passed unresolved. S04 SECOND"
        f" FAILURE handling applies; service continues per the maze"
        f" script while the desk sorts it.")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(support_tickets)")}
    values = {'email': case['email'], 'subject': subject,
              'category': 'billing', 'priority': 'normal',
              'status': 'open', 'escalated': 1,
              'escalate_reason': 'dunning_exhausted',
              'queue': 'billing', 'ticket_ref': ref,
              'source': 'dunning', 'escalation': None,
              'assigned_seat': None}
    use = [c for c in values if c in cols]
    cur = conn.cursor()
    cur.execute(
        f"INSERT INTO support_tickets ({', '.join(use)})"
        f" VALUES ({', '.join('?' for _ in use)})",
        tuple(values[c] for c in use))
    tid = cur.lastrowid
    conn.commit()
    if 'ticket_id' in {r[1] for r in conn.execute(
            "PRAGMA table_info(support_messages)")}:
        try:
            conn.execute(
                "INSERT INTO support_messages (ticket_id, role, content,"
                " via) VALUES (?, 'system', ?, 'dunning')", (tid, body))
            conn.commit()
        except sqlite3.OperationalError:
            pass
    return tid, ref


def escalate_case(conn, case, ticket_opener=None, at=None):
    """Open the billing ticket and mark the case escalated. Called
    ONLY by run_due once the grace deadline has passed with every
    step sent — never earlier, never for a resolved case."""
    if case['state'] != 'active':
        return case
    if ticket_opener is not None:
        tid, ref = ticket_opener(conn, case)
    else:
        tid, ref = _open_billing_ticket(conn, case, at=at)
    conn.execute(
        "UPDATE dunning_cases SET state = 'escalated', ticket_id = ?,"
        " ticket_ref = ?, updated_at = ? WHERE id = ?",
        (tid, ref, _now_iso(at), case['id']))
    conn.commit()
    return get_case(conn, case['id'])


# ---------------------------------------------------------------------
# The runner — what a scheduler / webhook sweep calls
# ---------------------------------------------------------------------

def _subscriber_status(conn, case):
    try:
        if case['subscriber_id'] is not None:
            row = conn.execute(
                "SELECT status FROM subscribers WHERE id = ?",
                (case['subscriber_id'],)).fetchone()
        elif case['email']:
            row = conn.execute(
                "SELECT status FROM subscribers WHERE email = ?",
                (case['email'],)).fetchone()
        else:
            return None
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


def run_due(conn, now=None, mailer=None):
    """One dunning pass at `now`: resolve cases whose subscriber is
    no longer past_due, fire every due step once, and escalate the
    cases whose sequence has exhausted (all steps sent AND the
    grace deadline reached). Returns a summary dict — the shape
    consolidated reports carry. With the execution flag off, sends
    are simulated and `mailer` is never touched."""
    ensure_tables(conn)
    now_s = _now_iso(now)
    now_d = _parse(now_s)
    if mailer is None:
        mailer = get_mailer()
    rows = conn.execute(
        "SELECT id FROM dunning_cases WHERE state = 'active'"
        " ORDER BY id").fetchall()
    sent, escalated, resolved = [], [], []
    for (cid,) in rows:
        case = get_case(conn, cid)
        status = _subscriber_status(conn, case)
        if status is not None and status != 'past_due':
            resolve_case(conn, cid, resolution=f'subscriber_{status}',
                         at=now_s)
            resolved.append(cid)
            continue
        already = {s['kind'] for s in list_sends(conn, cid)
                   if s['status'] in ('sent', 'simulated')}
        for kind, days in STEPS:
            if kind in already:
                continue
            due = _parse(case['failed_at']) + timedelta(days=days)
            if due <= now_d:
                rec = _record_send(
                    conn, case, kind,
                    due.strftime('%Y-%m-%dT%H:%M:%SZ'), now_s, mailer)
                if rec:
                    sent.append(rec)
                    already.add(kind)
        if all(k in already for k, _ in STEPS) and \
                _parse(case['escalate_at']) <= now_d:
            escalate_case(conn, get_case(conn, cid), at=now_s)
            escalated.append(cid)
    return {'at': now_s, 'execution_enabled': execution_enabled(),
            'sent': sent, 'escalated_case_ids': escalated,
            'resolved_case_ids': resolved}


# ---------------------------------------------------------------------
# 2.2 / P-02 — the proactive pre-expiry notice (S04 PROACTIVE
# REPLACEMENT line, automated): days before the recharge, so the
# card is fixed before it can fail.
# ---------------------------------------------------------------------

def send_pre_expiry_notice(conn, email=None, subscriber_id=None,
                             expiry_label=None, at=None, mailer=None):
    """Record (and, when live, send) one pre-expiry card notice.
    Deduped per subscriber + expiry label via a synthetic case row
    is NOT used — the notice rides dunning_sends with case_id NULL
    and a per-subscriber/month idempotency key."""
    ensure_tables(conn)
    if mailer is None:
        mailer = get_mailer()
    key_src = f"{subscriber_id or email}|{expiry_label or ''}"
    row = conn.execute(
        "SELECT id FROM dunning_sends WHERE kind = 'pre_expiry'"
        " AND idempotency_key = ?",
        (f'pre-expiry-{key_src}',)).fetchone()
    if row:
        return None
    case = {'id': None, 'subscriber_id': subscriber_id, 'email': email,
            'grace_deadline': None}
    subject, body = render_message('pre_expiry', case)
    live = execution_enabled()
    if live and mailer is None:
        raise RailInertError(
            'DUNNING_EXECUTION_ENABLED is on but no mailer is wired')
    status, mode = 'simulated', 'simulated'
    if live:
        status, mode = ('sent', 'live') if mailer(email, subject, body) \
            else ('failed', 'live')
    conn.execute(
        "INSERT INTO dunning_sends (case_id, kind, subscriber_id,"
        " email, subject, body, idempotency_key, mode, status,"
        " scheduled_at, sent_at) VALUES (NULL, 'pre_expiry', ?, ?, ?,"
        " ?, ?, ?, ?, ?, ?)",
        (subscriber_id, email, subject, body, f'pre-expiry-{key_src}',
         mode, status, _now_iso(at),
         _now_iso(at) if status != 'failed' else None))
    conn.commit()
    return {'kind': 'pre_expiry', 'mode': mode, 'status': status,
            'email': email}


def digest(conn, at=None):
    """The notifier surface, as DATA: open cases by state + the one
    line consolidated reports carry."""
    ensure_tables(conn)
    counts = {}
    for state in CASE_STATES:
        counts[state] = conn.execute(
            "SELECT COUNT(*) FROM dunning_cases WHERE state = ?",
            (state,)).fetchone()[0]
    sim = conn.execute(
        "SELECT COUNT(*) FROM dunning_sends WHERE status = 'simulated'"
    ).fetchone()[0]
    sent = conn.execute(
        "SELECT COUNT(*) FROM dunning_sends WHERE status = 'sent'"
    ).fetchone()[0]
    line = (f"dunning: {counts['active']} active,"
            f" {counts['escalated']} escalated,"
            f" {counts['resolved']} resolved"
            f" ({sent} sent live, {sim} simulated)")
    return {'counts': counts, 'sends_sent': sent,
            'sends_simulated': sim, 'line': line}
