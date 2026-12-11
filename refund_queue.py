#!/usr/bin/env python3
"""Owner's Refund Queue + Approve-All — James's rulings
(2026-12-07 17:03 ET, RJ-395 §R2.2 · 2026-12-10 01:56 ET).

THE LAW THIS IMPLEMENTS
  * Refunds come to James. No AI executes one — not a desk, not a
    rung, not the orchestrator. Desks PREPARE refund tickets to
    one-click readiness; James's click is the authorization.
  * At scale he does not click one-by-one and does not log into
    Square. The house dashboard carries the queue: a notifier
    (what's waiting, since when), the full pending list, and an
    APPROVE ALL button at the top. His one click authorizes the
    batch; the system then executes each item through the Square
    rail and logs every step.
  * A per-item remove control lets an item be struck from the list
    BEFORE the click; a struck item is never executed.
  * THE REFUND POLICY THE QUEUE SERVES (James's LRH ruling,
    2026-12-10 14:54 ET — HCO PL 23 Oct 1963 / 1 Aug 1966, Desk 2
    of the Refund Economics Dossier): a refund demand is granted
    IN FULL, at once — no fight, no delay, no changed-mind window.
    The demand window is 3 months from the end of the customer's
    last service; refunds are paid from the house reserve. The
    owner's Approve-All click above remains the authorization
    (his standing design, unchanged); 'at once' governs the
    handling around it. The one consequence LRH attaches: a
    customer who takes a refund is CLOSED to further service —
    execution stamps the subscriber record (closed_to_service_at)
    and writes the timeline event, so a later re-signup by that
    customer is flagged by service_closure(), never silently
    accepted. Flagging only: no sale is blocked by this module.

WHAT ALREADY EXISTED (built on, not duplicated):
  * support_fleet.py — refund-class tickets draw #SIL-REF-#### from
    the fleet series (support_ticket_counters, prefix 'REF') into
    the Owner's Refund Queue; app.py's _fleet_open_ticket files them.
    THE GAP (Dec 8 money battery, still true of the ticket alone):
    the ticket carried no amount, no customer number, no linked
    transaction, and no execution states — it was a label, not a
    queue. This module is the queue the label pointed at.
  * revenue_ledger (D1) — the payment-fact ledger a completed
    refund writes its fact to.
  * customer_crm.py — cycles + the retention timeline a refund
    marks (the cycle the refunded payment paid for closes as
    'refunded'; the fact lands on the customer's history).

GUARDRAILS, IN CODE (not in comments alone):
  * execute_item() REFUSES any item not covered by an approval
    record: the item must carry a batch_id whose refund_batches row
    exists and is stamped with who approved it and when. There is
    no code path from 'pending' to the rail that skips the batch.
  * approve_all() writes the batch approval record FIRST (an event
    in its own right: who · when · how many items · what total),
    then executes under it.
  * The rail ships INERT: execution_enabled() reads the
    REFUND_EXECUTION_ENABLED flag (default OFF). With the flag off,
    approve_all records the owner's approval and parks the batch at
    'approved' — the dashboard reviews end-to-end, nothing touches
    Square. Turning execution live is a separate switch-on.
  * Idempotency: an executed item is never picked up again, and
    every rail call carries the item's #SIL-REF number as the
    Square idempotency key, so even a retried call cannot
    double-refund at the provider.

All functions take a DBAPI connection (sqlite3), same discipline as
customer_crm.py / reviews.py — no app imports. Timestamps are
ISO-8601 UTC unless a caller passes its own.
"""

import os
import sqlite3

import customer_crm as crm

REFUND_PREFIX = 'REF'

# Item states: pending -> approved -> executing -> executed | failed
#              pending | failed -> removed (owner strike, pre-click)
ITEM_STATES = ('pending', 'approved', 'executing', 'executed',
               'failed', 'removed')

_TABLES = [
    """CREATE TABLE IF NOT EXISTS support_ticket_counters (
        queue TEXT PRIMARY KEY,
        last_seq INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS refund_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ref_no TEXT UNIQUE,
        subscriber_id INTEGER,
        customer_no TEXT,
        email TEXT,
        amount REAL NOT NULL,
        currency TEXT NOT NULL DEFAULT 'USD',
        reason TEXT,
        ticket_id INTEGER,
        ticket_ref TEXT,
        transaction_id TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        batch_id INTEGER,
        square_refund_id TEXT,
        error TEXT,
        requested_at TEXT,
        decided_at TEXT,
        executed_at TEXT,
        removed_at TEXT,
        removed_by TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS refund_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT UNIQUE,
        approved_by TEXT NOT NULL,
        approved_at TEXT NOT NULL,
        item_count INTEGER NOT NULL DEFAULT 0,
        total_amount REAL NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'USD',
        execution_mode TEXT NOT NULL DEFAULT 'inert',
        status TEXT NOT NULL DEFAULT 'approved',
        executed_count INTEGER NOT NULL DEFAULT 0,
        failed_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
]


def ensure_tables(conn):
    """Create this module's tables. Idempotent. (support_ticket_
    counters is app.py's fleet table — created here with the same
    DDL so the REF series is one series whichever door draws it.)"""
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    # Fix Wave 2 (L-7c): executing_at — the stamp that makes a
    # crashed 'executing' item findable and recoverable instead of
    # stranded invisibly (list_actionable shows pending/failed only).
    cols = [r[1] for r in cur.execute(
        "PRAGMA table_info(refund_requests)").fetchall()]
    if cols and "executing_at" not in cols:
        cur.execute(
            "ALTER TABLE refund_requests ADD COLUMN executing_at TEXT")
    # LRH form (James's ruling, 2026-12-10): the refundee-closed
    # stamp lives on the subscriber record. Additive + best-effort:
    # a bare book may have no subscribers table at all.
    try:
        sub_cols = [r[1] for r in cur.execute(
            "PRAGMA table_info(subscribers)").fetchall()]
        if sub_cols and "closed_to_service_at" not in sub_cols:
            cur.execute(
                "ALTER TABLE subscribers"
                " ADD COLUMN closed_to_service_at TEXT")
    except sqlite3.OperationalError:
        pass
    conn.commit()


STALE_EXECUTING_MINUTES = 30


def sweep_stale_executing(conn, stale_minutes=STALE_EXECUTING_MINUTES,
                          at=None):
    """Recovery for the invisible state (Fix Wave 2, L-7c): an item
    left in 'executing' by a crash between the rail call and the
    outcome write is invisible to the owner (not pending, not
    failed). Any 'executing' item whose stamp is older than
    stale_minutes — or carries no stamp at all (pre-fix rows) — is
    returned to 'failed' with a named error, so it reappears on the
    actionable list for the next round. Returns the count swept."""
    ensure_tables(conn)
    at = crm._now_iso(at)
    cur = conn.cursor()
    cur.execute(
        "UPDATE refund_requests SET status = 'failed',"
        " error = 'recovered from stale ''executing'' state"
        " (crash/timeout mid-execution) — safe to retry',"
        " executing_at = NULL"
        " WHERE status = 'executing'"
        " AND (executing_at IS NULL"
        "      OR executing_at < datetime(?, '-' || ? || ' minutes'))",
        (at, int(stale_minutes)))
    swept = cur.rowcount
    conn.commit()
    return swept


# ---------------------------------------------------------------------
# Numbering — the SAME fleet series the refund tickets draw from
# ---------------------------------------------------------------------

def _alloc_ref_seq(conn):
    cur = conn.cursor()
    row = cur.execute(
        "SELECT last_seq FROM support_ticket_counters WHERE queue = ?",
        (REFUND_PREFIX,)).fetchone()
    seq = (int(row[0]) + 1) if row else 1
    cur.execute(
        "INSERT OR REPLACE INTO support_ticket_counters (queue, last_seq)"
        " VALUES (?, ?)", (REFUND_PREFIX, seq))
    conn.commit()
    return seq


def format_ref_no(seq):
    """'#SIL-REF-0001' — support_fleet.format_ref's shape, one series."""
    return f'#SIL-REF-{int(seq):04d}'


# ---------------------------------------------------------------------
# Intake — a prepared refund lands in the queue as 'pending'
# ---------------------------------------------------------------------

def _subscriber_by_email(conn, email):
    if not email:
        return None
    for candidate in (email.strip().lower(), email.strip()):
        row = conn.execute(
            "SELECT id, customer_no FROM subscribers WHERE email = ?",
            (candidate,)).fetchone()
        if row is not None:
            return row
    return None


def enqueue_refund(conn, email=None, amount=None, reason=None,
                   currency='USD', ticket_id=None, ticket_ref=None,
                   transaction_id=None, ref_no=None, at=None):
    """Land one prepared refund request in the Owner's Queue.

    The desk (or the fleet intake) supplies the customer, the amount,
    the reason, the linked ticket and the transaction being
    refunded. The item lands 'pending' — visible on the dashboard,
    executable by nobody until the owner's Approve-All covers it.

    Idempotent per ticket / ref: an item already queued (in any
    non-removed state) for the same ticket is returned, not
    duplicated. Returns the queue record.
    """
    ensure_tables(conn)
    crm.ensure_tables(conn)
    if amount is None or float(amount) <= 0:
        raise ValueError('amount must be a positive figure')
    amount = float(amount)
    email = (email or '').strip().lower() or None
    reason = crm.scan_for_card_data((reason or '').strip())[1] or None

    cur = conn.cursor()
    existing = None
    if ref_no:
        existing = cur.execute(
            "SELECT id FROM refund_requests WHERE ref_no = ?",
            (ref_no,)).fetchone()
    if existing is None and ticket_id is not None:
        existing = cur.execute(
            "SELECT id FROM refund_requests WHERE ticket_id = ?"
            " AND status != 'removed'", (ticket_id,)).fetchone()
    if existing is not None:
        return get_item(conn, existing[0])

    subscriber_id = None
    customer_no = None
    sub = _subscriber_by_email(conn, email)
    if sub is not None:
        subscriber_id = sub[0]
        customer_no = crm.assign_customer_no(conn, subscriber_id)

    if not ref_no:
        ref_no = format_ref_no(_alloc_ref_seq(conn))
    requested_at = crm._now_iso(at)
    cur.execute(
        "INSERT INTO refund_requests (ref_no, subscriber_id, customer_no,"
        " email, amount, currency, reason, ticket_id, ticket_ref,"
        " transaction_id, status, requested_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
        (ref_no, subscriber_id, customer_no, email, amount, currency,
         reason, ticket_id, ticket_ref, transaction_id, requested_at))
    conn.commit()
    item_id = cur.lastrowid
    if subscriber_id is not None:
        crm.record_event(
            conn, subscriber_id, 'refund_requested', ref=ref_no,
            amount=amount, currency=currency,
            note=f'queued for the owner (ticket {ticket_ref or "-"})',
            at=requested_at)
    return get_item(conn, item_id)


def enqueue_from_ticket(conn, ticket_id, amount=None, reason=None,
                        transaction_id=None, at=None):
    """Queue the refund a fleet ticket already carries: the ticket's
    #SIL-REF-#### number becomes the queue item's number (one item,
    one number), its email the customer. Amount/reason/transaction
    come from the preparing desk — the ticket text alone doesn't
    carry figures, and the queue never invents them."""
    ensure_tables(conn)
    row = conn.execute(
        "SELECT id, email, ticket_ref, subject FROM support_tickets"
        " WHERE id = ?", (ticket_id,)).fetchone()
    if row is None:
        raise ValueError(f'no support ticket with id {ticket_id}')
    ref_no = row[2] if row[2] and row[2].startswith('#SIL-REF-') else None
    return enqueue_refund(
        conn, email=row[1], amount=amount,
        reason=reason if reason is not None else row[3],
        ticket_id=row[0], ticket_ref=row[2],
        transaction_id=transaction_id, ref_no=ref_no, at=at)


# ---------------------------------------------------------------------
# Reads — the dashboard list + the notifier digest
# ---------------------------------------------------------------------

_ITEM_COLS = ('id', 'ref_no', 'subscriber_id', 'customer_no', 'email',
              'amount', 'currency', 'reason', 'ticket_id', 'ticket_ref',
              'transaction_id', 'status', 'batch_id', 'square_refund_id',
              'error', 'requested_at', 'decided_at', 'executed_at',
              'removed_at', 'removed_by')


def _item_dict(conn, row, at=None):
    item = dict(zip(_ITEM_COLS, row))
    item['age_hours'] = _age_hours(item.get('requested_at'), at)
    return item


def _age_hours(requested_at, at=None):
    if not requested_at:
        return None
    from datetime import datetime, timezone
    try:
        req = datetime.strptime(requested_at[:19], '%Y-%m-%dT%H:%M:%S')
        now = (datetime.strptime(at[:19], '%Y-%m-%dT%H:%M:%S') if at
               else datetime.now(timezone.utc).replace(tzinfo=None))
    except (ValueError, TypeError):
        return None
    return round((now - req).total_seconds() / 3600.0, 1)


def get_item(conn, item_id):
    ensure_tables(conn)
    row = conn.execute(
        "SELECT id, ref_no, subscriber_id, customer_no, email, amount,"
        " currency, reason, ticket_id, ticket_ref, transaction_id,"
        " status, batch_id, square_refund_id, error, requested_at,"
        " decided_at, executed_at, removed_at, removed_by"
        " FROM refund_requests WHERE id = ?", (item_id,)).fetchone()
    return _item_dict(conn, row) if row else None


def list_actionable(conn, at=None, limit=500):
    """What the owner sees: everything awaiting his click or left
    over from a failed round — 'pending' plus 'failed' (a failed
    item stays listed for the next round, with its error). Oldest
    first: the queue is a queue."""
    ensure_tables(conn)
    # L-7c: recover crashed 'executing' items first so they reappear
    # here as 'failed' instead of stranding invisibly.
    try:
        sweep_stale_executing(conn, at=at)
    except Exception:
        pass
    rows = conn.execute(
        "SELECT id, ref_no, subscriber_id, customer_no, email, amount,"
        " currency, reason, ticket_id, ticket_ref, transaction_id,"
        " status, batch_id, square_refund_id, error, requested_at,"
        " decided_at, executed_at, removed_at, removed_by"
        " FROM refund_requests WHERE status IN ('pending', 'failed')"
        " ORDER BY id ASC LIMIT ?", (limit,)).fetchall()
    return [_item_dict(conn, r, at=at) for r in rows]


def list_all(conn, at=None, limit=500):
    """The full book, newest last — executed and removed included,
    for the dashboard's history view and audits."""
    ensure_tables(conn)
    rows = conn.execute(
        "SELECT id, ref_no, subscriber_id, customer_no, email, amount,"
        " currency, reason, ticket_id, ticket_ref, transaction_id,"
        " status, batch_id, square_refund_id, error, requested_at,"
        " decided_at, executed_at, removed_at, removed_by"
        " FROM refund_requests ORDER BY id ASC LIMIT ?",
        (limit,)).fetchall()
    return [_item_dict(conn, r, at=at) for r in rows]


def digest(conn, at=None):
    """The notifier surface, as DATA: what consolidated reports and
    patrol jobs read. Shape:
        {count, total, currency, oldest_age_hours, items: [...],
         line: 'N refunds waiting, $X total, oldest Yh'}
    'count' covers the actionable list (pending + failed)."""
    items = list_actionable(conn, at=at)
    total = round(sum(i['amount'] for i in items), 2)
    currencies = sorted({i['currency'] for i in items})
    currency = currencies[0] if len(currencies) == 1 else 'MIXED'
    oldest = max((i['age_hours'] for i in items
                  if i['age_hours'] is not None), default=None)
    if items:
        age_txt = f"{oldest:g}h" if oldest is not None else '?'
        line = (f"{len(items)} refund{'s' if len(items) != 1 else ''}"
                f" waiting, ${total:,.2f} total, oldest {age_txt}")
    else:
        line = '0 refunds waiting'
    return {'count': len(items), 'total': total, 'currency': currency,
            'oldest_age_hours': oldest, 'items': items, 'line': line}


# ---------------------------------------------------------------------
# The owner's strike — remove an item before the click
# ---------------------------------------------------------------------

def remove_item(conn, item_id, removed_by='owner', note=None, at=None):
    """Strike an item from the list. Only an actionable item
    (pending / failed) can be struck; an executed refund is a fact
    and can never be un-listed. A struck item is never executed —
    approve_all only ever picks up pending/failed items that have
    not been removed."""
    ensure_tables(conn)
    item = get_item(conn, item_id)
    if item is None:
        raise ValueError(f'no refund request with id {item_id}')
    if item['status'] not in ('pending', 'failed'):
        raise ValueError(
            f"cannot remove an item in state '{item['status']}'")
    cur = conn.cursor()
    cur.execute(
        "UPDATE refund_requests SET status = 'removed', removed_at = ?,"
        " removed_by = ?, decided_at = ? WHERE id = ?",
        (crm._now_iso(at), removed_by, crm._now_iso(at), item_id))
    conn.commit()
    if item['subscriber_id'] is not None:
        crm.record_event(
            conn, item['subscriber_id'], 'refund_removed',
            ref=item['ref_no'], amount=item['amount'],
            currency=item['currency'],
            note=(note or 'struck from the queue by the owner'), at=at)
    return get_item(conn, item_id)


# ---------------------------------------------------------------------
# The rail — Square, isolated. INERT unless the switch-on flag is set.
# ---------------------------------------------------------------------

def execution_enabled():
    """The switch-on flag. Default OFF: the execute path ships
    inert. Turning refunds live is a separate, deliberate act —
    REFUND_EXECUTION_ENABLED=1 in the service environment, with the
    Square token present."""
    return os.environ.get('REFUND_EXECUTION_ENABLED', '').strip().lower() \
        in ('1', 'true', 'on', 'yes')


class RailInertError(RuntimeError):
    """Raised when execution is attempted with the flag off."""


class SquareRefundRail:
    """The one place a refund touches Square: POST /v2/refunds.
    Constructed only when execution is switched on; every call
    carries the item's ref number as the idempotency key."""

    def __init__(self, access_token=None, base_url=None):
        self.access_token = (
            access_token or os.environ.get('SQUARE_ACCESS_TOKEN') or '')
        self.base_url = (base_url or os.environ.get(
            'SQUARE_API_BASE', 'https://connect.squareup.com')).rstrip('/')

    def refund(self, payment_id, amount_cents, currency, idempotency_key,
               reason=None):
        import json
        import urllib.request
        if not self.access_token:
            raise RailInertError('SQUARE_ACCESS_TOKEN not configured')
        body = {'idempotency_key': idempotency_key,
                'payment_id': payment_id,
                'amount_money': {'amount': int(amount_cents),
                                 'currency': currency}}
        if reason:
            body['reason'] = str(reason)[:192]
        req = urllib.request.Request(
            f'{self.base_url}/v2/refunds',
            data=json.dumps(body).encode('utf-8'), method='POST',
            headers={'Authorization': f'Bearer {self.access_token}',
                     'Content-Type': 'application/json',
                     'Square-Version': '2024-12-18'})
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
        refund = payload.get('refund') or {}
        if not refund.get('id'):
            raise RuntimeError(f'Square refund returned no id: {payload}')
        return {'refund_id': refund['id'],
                'status': refund.get('status', 'COMPLETED')}


def get_rail():
    """The production rail, or None while execution is inert."""
    if not execution_enabled():
        return None
    return SquareRefundRail()


# ---------------------------------------------------------------------
# Approval + execution — the click, and what it sets in motion
# ---------------------------------------------------------------------

def _format_batch_no(batch_id):
    return f'SLV-RFB-{int(batch_id):04d}'


def approve_all(conn, approved_by, rail=None, at=None):
    """THE CLICK. Records the owner's batch approval FIRST (who ·
    when · the items and total it covers — the approval is itself
    an event), then executes every actionable item under it.

    rail: the refund rail to execute through. When None, the
    production rail is used — which is None while the execution
    flag is off, so the batch parks at 'approved' (mode 'inert')
    and nothing touches Square. Tests pass a mock rail.

    Returns the batch record with per-item outcomes.
    """
    ensure_tables(conn)
    crm.ensure_tables(conn)
    if not approved_by:
        raise ValueError('approved_by required — an approval with no '
                         'approver is not an approval')
    at = crm._now_iso(at)
    items = list_actionable(conn, at=at)
    total = round(sum(i['amount'] for i in items), 2)
    currencies = sorted({i['currency'] for i in items})
    currency = currencies[0] if len(currencies) == 1 else 'USD'
    if rail is None:
        rail = get_rail()
    mode = 'live' if rail is not None else 'inert'

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO refund_batches (approved_by, approved_at,"
        " item_count, total_amount, currency, execution_mode, status)"
        " VALUES (?, ?, ?, ?, ?, ?, 'approved')",
        (approved_by, at, len(items), total, currency, mode))
    batch_id = cur.lastrowid
    batch_no = _format_batch_no(batch_id)
    cur.execute("UPDATE refund_batches SET batch_no = ? WHERE id = ?",
                (batch_no, batch_id))
    for item in items:
        cur.execute(
            "UPDATE refund_requests SET batch_id = ?, status = 'approved',"
            " decided_at = ? WHERE id = ? AND status IN ('pending',"
            " 'failed')", (batch_id, at, item['id']))
    conn.commit()

    outcomes = []
    if rail is not None:
        for item in items:
            outcomes.append(execute_item(conn, item['id'], rail=rail,
                                         at=at))
    executed = sum(1 for o in outcomes if o['status'] == 'executed')
    failed = sum(1 for o in outcomes if o['status'] == 'failed')
    status = ('executed' if mode == 'live' and failed == 0 else
              'partial' if mode == 'live' else 'approved')
    cur.execute(
        "UPDATE refund_batches SET status = ?, executed_count = ?,"
        " failed_count = ? WHERE id = ?",
        (status, executed, failed, batch_id))
    conn.commit()
    return {'batch_id': batch_id, 'batch_no': batch_no,
            'approved_by': approved_by, 'approved_at': at,
            'item_count': len(items), 'total_amount': total,
            'currency': currency, 'execution_mode': mode,
            'status': status, 'executed_count': executed,
            'failed_count': failed, 'outcomes': outcomes}


def execute_item(conn, item_id, rail, at=None):
    """Execute ONE queued refund through the rail. The guardrail
    lives here: the item must be covered by an approval record (a
    refund_batches row naming who approved it and when, with this
    item stamped into it). Anything else is refused — there is no
    path from 'pending' to the rail that skips the owner's click.

    On success: the ledger fact is written, the customer's cycle is
    marked 'refunded' and the fact lands on their timeline, and the
    linked ticket closes with the outcome. On failure the item
    stays listed as 'failed' with its error for the next round —
    one failure never blocks the batch.
    """
    ensure_tables(conn)
    crm.ensure_tables(conn)
    item = get_item(conn, item_id)
    if item is None:
        raise ValueError(f'no refund request with id {item_id}')
    if item['status'] == 'executed':
        return item  # idempotent: a re-click never re-refunds
    if item['status'] not in ('approved', 'failed'):
        raise PermissionError(
            f"refund {item['ref_no']} is '{item['status']}' — execution"
            ' requires the owner\'s Approve-All first')
    batch = None
    if item['batch_id'] is not None:
        row = conn.execute(
            "SELECT id, approved_by, approved_at FROM refund_batches"
            " WHERE id = ?", (item['batch_id'],)).fetchone()
        if row is not None:
            batch = {'id': row[0], 'approved_by': row[1],
                     'approved_at': row[2]}
    if batch is None:
        raise PermissionError(
            f"refund {item['ref_no']} has no approval record — refused")
    if rail is None:
        raise RailInertError('no rail available (execution is inert)')

    at = crm._now_iso(at)
    cur = conn.cursor()
    # L-7c: stamp the execution start so a crash from here on is a
    # recoverable, visible state (sweep_stale_executing), never an
    # invisible strand.
    cur.execute(
        "UPDATE refund_requests SET status = 'executing', error = NULL,"
        " executing_at = ? WHERE id = ?", (at, item_id))
    conn.commit()
    try:
        result = rail.refund(
            payment_id=item['transaction_id'],
            amount_cents=int(round(item['amount'] * 100)),
            currency=item['currency'],
            idempotency_key=item['ref_no'].lstrip('#'),
            reason=item['reason'])
    except Exception as e:
        cur.execute(
            "UPDATE refund_requests SET status = 'failed', error = ?,"
            " executing_at = NULL WHERE id = ?", (str(e)[:500], item_id))
        conn.commit()
        return get_item(conn, item_id)

    square_refund_id = result.get('refund_id')
    cur.execute(
        "UPDATE refund_requests SET status = 'executed',"
        " square_refund_id = ?, executed_at = ?, error = NULL,"
        " executing_at = NULL"
        " WHERE id = ?", (square_refund_id, at, item_id))
    conn.commit()
    _record_refund_effects(conn, item, square_refund_id, at)
    return get_item(conn, item_id)


def _record_refund_effects(conn, item, square_refund_id, at):
    """The bookkeeping a completed refund sets in motion: the D1
    ledger fact, the cycle mark, the timeline entry, the ticket
    close. Each leg is best-effort against tables a bare book may
    lack — the refund itself is already a fact at Square."""
    cur = conn.cursor()
    # 1. The ledger fact (D1): the refund, its amount, its transaction.
    # Fix Wave 2 (L-7a): deduped on (transaction_id, 'refunded') like
    # the webhook's own ledger writes — a refund recorded by BOTH the
    # queue execution and the Square refund webhook must book once.
    try:
        already = cur.execute(
            "SELECT COUNT(1) FROM revenue_ledger WHERE"
            " transaction_id = ? AND status = 'refunded'",
            (item['transaction_id'],)).fetchone()
        if not (already and int(already[0]) > 0):
            cur.execute(
                "INSERT INTO revenue_ledger (subscriber_id, customer_email,"
                " amount, currency, status, transaction_id, source,"
                " created_at) VALUES (?, ?, ?, ?, 'refunded', ?,"
                " 'owner-refund-queue', ?)",
                (item['subscriber_id'], item['email'], item['amount'],
                 item['currency'], item['transaction_id'], at))
            conn.commit()
    except sqlite3.OperationalError:
        pass  # ledger absent in a bare test book — linkage is additive
    # 2. The cycle mark: the cycle the refunded payment paid for
    #    closes as 'refunded'; absent that linkage, the open cycle.
    if item['subscriber_id'] is not None:
        cycle_no = None
        try:
            row = cur.execute(
                "SELECT cycle_no FROM revenue_ledger WHERE"
                " transaction_id = ? AND subscriber_id = ? AND"
                " cycle_no IS NOT NULL ORDER BY id DESC LIMIT 1",
                (item['transaction_id'], item['subscriber_id'])).fetchone()
            cycle_no = row[0] if row else None
        except sqlite3.OperationalError:
            cycle_no = None
        if cycle_no is not None:
            cur.execute(
                "UPDATE customer_cycles SET status = 'refunded',"
                " closed_at = ? WHERE subscriber_id = ? AND cycle_no = ?"
                " AND status != 'refunded'",
                (at, item['subscriber_id'], cycle_no))
        else:
            cur.execute(
                "UPDATE customer_cycles SET status = 'refunded',"
                " closed_at = ? WHERE subscriber_id = ?"
                " AND status = 'open'",
                (at, item['subscriber_id']))
        conn.commit()
        # 3. The timeline fact.
        crm.record_event(
            conn, item['subscriber_id'], 'refund_executed',
            ref=item['ref_no'], amount=item['amount'],
            currency=item['currency'],
            note=f'refund executed via Square ({square_refund_id});'
                 f' batch-approved by the owner', at=at)
    # 4b. The LRH consequence (James's ruling, 2026-12-10): a
    #     customer who takes a refund is closed to further service.
    #     Stamp the subscriber record and write the timeline event,
    #     so a later re-signup by this customer is flagged (see
    #     service_closure()), never silently accepted. Flagging
    #     only — nothing here blocks a sale.
    if item['subscriber_id'] is not None:
        try:
            cur.execute(
                "UPDATE subscribers SET closed_to_service_at = ?"
                " WHERE id = ? AND closed_to_service_at IS NULL",
                (at, item['subscriber_id']))
            conn.commit()
        except sqlite3.OperationalError:
            pass  # subscribers table/column absent in a bare book
        crm.record_event(
            conn, item['subscriber_id'], 'closed_to_further_service',
            ref=item['ref_no'], amount=item['amount'],
            currency=item['currency'],
            note='refundee closed to further service (LRH refund'
                 ' policy; no re-sale) — a re-signup by this'
                 ' customer must be flagged, not silently accepted',
            at=at)
    # 4c. A refunded PASS payment ends the pass entitlement
    #     (2026-12-10 build): the passes row flips to 'refunded' so
    #     the beat's entitlement guard stops serving at once. The
    #     ledger fact, MK transition and closure stamp above already
    #     cover the money + LRH legs for pass and subscription alike.
    try:
        import passes as _passes_fx
        _prow_fx = _passes_fx.find_by_tx(conn, item['transaction_id'])
        if _prow_fx:
            _passes_fx.mark_refunded_status(conn, _prow_fx)
    except Exception:
        pass
    # 4. The linked ticket closes with the outcome (RJ-395: after the
    #    click, the desk confirms and closes with the reference).
    if item['ticket_id'] is not None:
        try:
            cur.execute(
                "UPDATE support_tickets SET status = 'resolved',"
                " resolved_at = ? WHERE id = ?",
                (at, item['ticket_id']))
            cur.execute(
                "INSERT INTO support_messages (ticket_id, role,"
                " content, via) VALUES (?, 'system', ?, 'refund-queue')",
                (item['ticket_id'],
                 f"Refund {item['ref_no']} executed by the owner's"
                 f" approval — Square refund {square_refund_id},"
                 f" {item['currency']} {item['amount']:.2f}." ))
            conn.commit()
        except sqlite3.OperationalError:
            pass  # ticket store absent in a bare book


def service_closure(conn, email=None, subscriber_id=None):
    """The re-signup FLAG (LRH form, James's ruling 2026-12-10):
    returns {'closed': True, 'closed_at': ..., 'subscriber_id': ...}
    when this customer has taken a refund and is therefore closed
    to further service, else {'closed': False}. Read-only — it
    flags; it never blocks. Signup surfaces consult it so a
    refundee's return is a named event, not a silent acceptance."""
    ensure_tables(conn)
    row = None
    try:
        if subscriber_id is not None:
            row = conn.execute(
                "SELECT id, closed_to_service_at FROM subscribers"
                " WHERE id = ?", (subscriber_id,)).fetchone()
        elif email:
            sub = _subscriber_by_email(conn, email)
            if sub is not None:
                row = conn.execute(
                    "SELECT id, closed_to_service_at FROM subscribers"
                    " WHERE id = ?", (sub[0],)).fetchone()
    except sqlite3.OperationalError:
        row = None  # no subscribers table / no closure column yet
    if row is not None and row[1]:
        return {'closed': True, 'closed_at': row[1],
                'subscriber_id': row[0]}
    return {'closed': False, 'closed_at': None,
            'subscriber_id': row[0] if row is not None else None}


def list_batches(conn, limit=50):
    """Approval records, newest first — the audit read of who
    clicked what, when, and what it covered."""
    ensure_tables(conn)
    cur = conn.execute(
        "SELECT id, batch_no, approved_by, approved_at, item_count,"
        " total_amount, currency, execution_mode, status,"
        " executed_count, failed_count FROM refund_batches"
        " ORDER BY id DESC LIMIT ?", (limit,))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]
