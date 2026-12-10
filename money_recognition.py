"""
Money-keeping recognition ledger (MK-1) + dispute evidence pack
(D-playbook) — Fix Wave 2, 2026-12-10, from
MONEY-KEEPING-PLAN-2026-12-10.md §3A/§3B/§3D.

BOOKKEEPING ONLY. This module never moves money, never calls Square,
never sends mail. It records, per charge, whether the money is still
HELD (inside its dispute window, not yet earned) or has GRADUATED
(earned: the period's issues provably delivered, the window closed
claim-free, and the charge law-clean). Until all three hold, a charge
is NOT the house's money — refunds pay out of the held pool (MK-4);
only a late chargeback can touch graduated money.

Window: ~120 days by default (Visa 13.2 / MC 4853 / Visa 10.4 class
windows), overridable with MK_DISPUTE_WINDOW_DAYS.

States: held -> graduated | refunded | disputed | charged-back.
A dispute that is WON returns the charge to 'held' (its window keeps
running); LOST/ACCEPTED moves it to 'charged-back'.

The evidence pack (D-playbook) assembles, per subscriber, everything
a dispute answer is built from — subscriber record, ledger rows,
delivery proof (subscriber_issues + delivery_logs), ratings, refund
queue history, recognition rows — from standing records only.
Square gives the seller 7 days to submit evidence; the pack is the
one-call assembly of that evidence.
"""
import os
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger("silvius.money_recognition")

WINDOW_DAYS = int(os.environ.get("MK_DISPUTE_WINDOW_DAYS", "120"))

STATES = ("held", "graduated", "refunded", "disputed", "charged-back")
TERMINAL_STATES = ("graduated", "refunded", "charged-back")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def ensure_schema(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS charge_recognition (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id TEXT UNIQUE,
            subscriber_id INTEGER,
            customer_email TEXT,
            amount REAL,
            currency TEXT DEFAULT 'USD',
            charged_at TEXT,
            window_close_at TEXT,
            state TEXT DEFAULT 'held',
            delivered_proven INTEGER DEFAULT 0,
            law_clean INTEGER DEFAULT 1,
            graduated_at TEXT,
            updated_at TEXT
        )
        """)
    conn.commit()


def record_charge(conn, transaction_id, amount, email=None,
                  subscriber_id=None, currency="USD", charged_at=None):
    """Open the held window for a charge. Idempotent on
    transaction_id: a re-delivered webhook never re-opens or resets
    a window. Returns the row dict."""
    ensure_schema(conn)
    charged = charged_at or _now()
    if isinstance(charged, str):
        charged_dt = datetime.fromisoformat(charged.replace("Z", ""))
    else:
        charged_dt = charged
    close_dt = charged_dt + timedelta(days=WINDOW_DAYS)
    conn.execute(
        "INSERT OR IGNORE INTO charge_recognition "
        "(transaction_id, subscriber_id, customer_email, amount, currency,"
        " charged_at, window_close_at, state, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'held', ?)",
        (transaction_id, subscriber_id, email,
         float(amount) if amount is not None else None, currency,
         _iso(charged_dt), _iso(close_dt), _iso(_now())))
    conn.commit()
    return get_charge(conn, transaction_id)


def get_charge(conn, transaction_id):
    ensure_schema(conn)
    row = conn.execute(
        "SELECT * FROM charge_recognition WHERE transaction_id = ?",
        (transaction_id,)).fetchone()
    if row is None:
        return None
    cols = [d[0] for d in conn.execute(
        "SELECT * FROM charge_recognition LIMIT 0").description]
    return dict(zip(cols, row))


def set_state(conn, transaction_id, state):
    """Move a charge's recognition state. Unknown charges are a
    no-op (returns False) — a refund/dispute for money booked before
    this ledger existed is still booked in revenue_ledger by the
    webhook; it simply has no recognition row to move."""
    if state not in STATES:
        raise ValueError(f"unknown recognition state: {state}")
    ensure_schema(conn)
    cur = conn.execute(
        "UPDATE charge_recognition SET state = ?, updated_at = ? "
        "WHERE transaction_id = ?",
        (state, _iso(_now()), transaction_id))
    conn.commit()
    return cur.rowcount > 0


def mark_delivered_proven(conn, transaction_id=None, email=None):
    """Stamp delivered_proven on held charges — the delivery proof
    leg of the graduation test. Matches by transaction id, or by
    subscriber email (all their held charges)."""
    ensure_schema(conn)
    if transaction_id:
        cur = conn.execute(
            "UPDATE charge_recognition SET delivered_proven = 1,"
            " updated_at = ? WHERE transaction_id = ?",
            (_iso(_now()), transaction_id))
    elif email:
        cur = conn.execute(
            "UPDATE charge_recognition SET delivered_proven = 1,"
            " updated_at = ? WHERE customer_email = ? AND state = 'held'",
            (_iso(_now()), email))
    else:
        return 0
    conn.commit()
    return cur.rowcount


def refresh_graduation(conn, now=None):
    """Graduate every held charge whose window has closed claim-free
    with delivery proven and the charge law-clean. Returns the list
    of transaction ids graduated by this pass."""
    ensure_schema(conn)
    now = now or _now()
    rows = conn.execute(
        "SELECT transaction_id FROM charge_recognition "
        "WHERE state = 'held' AND delivered_proven = 1 AND law_clean = 1 "
        "AND window_close_at <= ?",
        (_iso(now),)).fetchall()
    graduated = []
    for (tx,) in rows:
        conn.execute(
            "UPDATE charge_recognition SET state = 'graduated',"
            " graduated_at = ?, updated_at = ? WHERE transaction_id = ?",
            (_iso(now), _iso(now), tx))
        graduated.append(tx)
    if graduated:
        conn.commit()
    return graduated


def summary(conn):
    """Held vs graduated picture for the refund dashboard / reports:
    counts and totals per state."""
    ensure_schema(conn)
    out = {s: {"count": 0, "total": 0.0} for s in STATES}
    for state, n, total in conn.execute(
            "SELECT state, COUNT(*), COALESCE(SUM(amount), 0) "
            "FROM charge_recognition GROUP BY state").fetchall():
        if state in out:
            out[state] = {"count": int(n), "total": float(total)}
    return out


# ---------------------------------------------------------------------
# D-playbook: the per-subscriber dispute evidence pack.
# ---------------------------------------------------------------------

def _rows(conn, sql, params=()):
    try:
        cur = conn.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.debug("evidence pack query failed (%s): %s", sql[:60], e)
        return []


def evidence_pack(conn, email):
    """Assemble the dispute evidence pack for one subscriber from
    standing records. Class defaults (money plan §3D, D-1 as
    superseded by James's LRH ruling, 2026-12-10 14:54 ET):
      D-1 refund demand (LRH form: grant in full at once for any
      demand inside 3 months of the end of the last service;
      refundee closed to further service) · D-2 never-received
      (check the delivery
      proof FIRST — a failed delivery is a full refund at once) ·
      D-3 cancelled-but-charged (cancellation predating the charge
      is a refund + incident) · D-4 household/unauthorized (refund
      and close, never fight the holder) · D-5 stolen (accept the
      dispute, close + suppress) · D-6 duplicate (refund on sight).
    The pack carries the records those decisions read; it decides
    nothing itself."""
    ensure_schema(conn)
    email = (email or "").strip().lower()
    subscriber = _rows(
        conn,
        "SELECT id, email, plan, status, join_date,"
        " trial_expires_at, period_ends_at, cancelled_at,"
        " cancel_reason, customer_no, square_customer_id,"
        " square_subscription_id, last_newsletter_sent_at"
        " FROM subscribers WHERE email = ?", (email,))
    sub = subscriber[0] if subscriber else None
    sub_id = sub["id"] if sub else None
    pack = {
        "email": email,
        "subscriber": sub,
        "charges": _rows(
            conn,
            "SELECT transaction_id, amount, currency, status,"
            " created_at FROM revenue_ledger"
            " WHERE customer_email = ? OR subscriber_id = ?"
            " ORDER BY id",
            (email, sub_id)),
        "recognition": _rows(
            conn,
            "SELECT transaction_id, amount, charged_at,"
            " window_close_at, state, delivered_proven, law_clean"
            " FROM charge_recognition"
            " WHERE customer_email = ? OR subscriber_id = ?"
            " ORDER BY id",
            (email, sub_id)),
        "delivery_proof": {
            "issues": _rows(
                conn,
                "SELECT issue_number, subject, sent_at, status"
                " FROM subscriber_issues WHERE subscriber_id = ?"
                " ORDER BY issue_number", (sub_id,)) if sub_id else [],
            "delivery_logs": _rows(
                conn,
                "SELECT subject, status, article_id, created_at"
                " FROM delivery_logs WHERE email = ? ORDER BY id",
                (email,)),
        },
        "cancellations": _rows(
            conn,
            "SELECT cancelled_by, reason, source, created_at"
            " FROM subscriber_cancellations"
            " WHERE subscriber_id = ? OR email = ? ORDER BY id",
            (sub_id, email)),
        # LRH form (James's ruling, 2026-12-10): a customer who
        # took a refund is closed to further service. The closure
        # stamp lives on the subscriber record (refund_queue marks
        # it at execution); [] when the column/table is absent.
        "service_closure": _rows(
            conn,
            "SELECT closed_to_service_at FROM subscribers"
            " WHERE email = ? AND closed_to_service_at IS NOT NULL",
            (email,)),
        "ratings": _rows(
            conn,
            "SELECT article_id, rating, created_at FROM issue_ratings"
            " WHERE email = ? ORDER BY id", (email,)),
        "refund_queue": _rows(
            conn,
            "SELECT ref_no, amount, currency, reason, status,"
            " transaction_id, requested_at, resolved_at"
            " FROM refund_requests WHERE email = ? ORDER BY id",
            (email,)) if _table_exists(conn, "refund_requests") else [],
        "playbook": {
            "D-1": "refund demand (LRH form): grant in full at"
                   " once — any demand within 3 months of the end"
                   " of the customer's last service, paid from the"
                   " reserve; the refundee is closed to further"
                   " service (no re-sale)",
            "D-2": "never-received: check delivery_proof first;"
                   " delivery failed = refund in full immediately",
            "D-3": "cancelled-but-charged: a cancellation predating"
                   " the charge = refund + incident",
            "D-4": "household/unauthorized: refund and close — never"
                   " fight the holder",
            "D-5": "stolen: accept the dispute, close + suppress",
            "D-6": "duplicate: refund on sight",
            "evidence_deadline": "Square gives the seller 7 days to"
                                 " submit dispute evidence; the bank"
                                 " decides in ~90 days, final at Square",
        },
    }
    return pack


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
        " AND name = ?", (name,)).fetchone()
    return bool(row and row[0])
