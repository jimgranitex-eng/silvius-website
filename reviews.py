#!/usr/bin/env python3
"""Reviews + referrals intake — James's order (2026-12-10 01:39 ET).

THE GAP THIS CLOSES
  Until tonight the machine had NO surface where a customer could
  leave a review, a success story, a gratitude note, or a referral:
  every candidate route on the live site (/reviews, /testimonials,
  /success-stories, /refer*, /feedback) answered 404, and the tree
  held no route, table, or page for one (the only "reviews" in the
  codebase are the internal legal/compliance queue and per-issue
  star ratings — neither is a customer surface). Verified in
  REVIEWS-SURFACE-2026-12-10.md.

WHAT THIS MODULE ADDS
  1. customer_reviews — public submissions of three kinds (review ·
     success_story · gratitude). Every submission lands in a
     MODERATION QUEUE (status 'pending'); nothing displays until a
     human approves it. An approved review displays with the
     customer's house number (SLV-C-######, via customer_crm) and
     the issue / transaction it relates to, where the customer gave
     one. Each review also carries its own public number
     (SLV-RVW-####) from the same counter stock as the rest of the
     numbering law.
  2. referrals — a customer names someone who should hear about
     Silvius. The record holds NAMES + EMAILS ONLY (referrer and
     referred) plus an optional note. Square-Collects rule: no card
     data anywhere — free text is run through customer_crm's card
     guard before storage, exactly like CRM notes.
  3. Synchrony — when the submitter is a known subscriber, the touch
     lands on their retention timeline (customer_events) as
     'review_submitted' / 'referral_made', so the follow-up work
     (Hydra's side, per MSG-2026-12-10-62) reads from the same book
     as everything else.

All functions take a DBAPI connection (sqlite3), same discipline as
customer_crm.py — no app imports, safe for standalone scripts.
Timestamps are ISO-8601 UTC unless a caller passes its own.
"""

import sqlite3

import customer_crm as crm

REVIEW_KINDS = ('review', 'success_story', 'gratitude')

_TABLES = [
    """CREATE TABLE IF NOT EXISTS customer_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_no TEXT,
        subscriber_id INTEGER,
        customer_no TEXT,
        email TEXT,
        display_name TEXT,
        kind TEXT NOT NULL DEFAULT 'review',
        rating INTEGER,
        title TEXT,
        body TEXT NOT NULL,
        issue_ref TEXT,
        transaction_ref TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        moderated_by TEXT,
        moderated_at TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS referrals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_subscriber_id INTEGER,
        referrer_customer_no TEXT,
        referrer_name TEXT,
        referrer_email TEXT NOT NULL,
        referred_name TEXT,
        referred_email TEXT NOT NULL,
        note TEXT,
        status TEXT NOT NULL DEFAULT 'recorded',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
]


def ensure_tables(conn):
    """Create this module's tables. Idempotent."""
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    conn.commit()


def format_review_no(seq):
    return f'SLV-RVW-{int(seq):04d}'


def _subscriber_by_email(conn, email):
    if not email:
        return None
    row = conn.execute(
        "SELECT id, customer_no FROM subscribers WHERE email = ?",
        (email.strip().lower(),)).fetchone()
    if row is None:
        # subscribers store emails as given; try the exact form too
        row = conn.execute(
            "SELECT id, customer_no FROM subscribers WHERE email = ?",
            (email.strip(),)).fetchone()
    return row


def _guard(text):
    """Run free text through the card guard; returns redacted text.
    Digits that form a Luhn-valid card number never reach storage."""
    if not text:
        return text
    _, redacted = crm.scan_for_card_data(text)
    return redacted


# ---------------------------------------------------------------------
# Reviews / success stories / gratitude
# ---------------------------------------------------------------------

def submit_review(conn, email=None, display_name=None, kind='review',
                  rating=None, title=None, body=None, issue_ref=None,
                  transaction_ref=None, at=None):
    """Queue one public submission for moderation. Returns the stored
    record (status 'pending' — it displays nowhere until approved).

    A known subscriber's submission is stamped with their SLV-C
    number (assigned on the spot if they never had one) and lands on
    their retention timeline. An unknown email still queues — the
    surface is public — it just carries no customer number."""
    ensure_tables(conn)
    crm.ensure_tables(conn)
    if kind not in REVIEW_KINDS:
        raise ValueError(f'kind must be one of {REVIEW_KINDS}')
    body = (body or '').strip()
    if not body:
        raise ValueError('body required')
    if rating is not None:
        rating = int(rating)
        if not 1 <= rating <= 5:
            raise ValueError('rating must be 1..5')
    email = (email or '').strip() or None
    display_name = _guard((display_name or '').strip()) or None
    title = _guard((title or '').strip()) or None
    body = _guard(body)
    issue_ref = (str(issue_ref).strip() if issue_ref else None) or None
    transaction_ref = (str(transaction_ref).strip()
                       if transaction_ref else None) or None

    subscriber_id = None
    customer_no = None
    sub = _subscriber_by_email(conn, email)
    if sub is not None:
        subscriber_id = sub[0]
        customer_no = crm.assign_customer_no(conn, subscriber_id)

    review_no = format_review_no(crm._next_seq(conn, 'review_no'))
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO customer_reviews (review_no, subscriber_id,"
        " customer_no, email, display_name, kind, rating, title, body,"
        " issue_ref, transaction_ref, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
        (review_no, subscriber_id, customer_no, email, display_name,
         kind, rating, title, body, issue_ref, transaction_ref,
         crm._now_iso(at)))
    conn.commit()
    review_id = cur.lastrowid
    if subscriber_id is not None:
        crm.record_event(conn, subscriber_id, 'review_submitted',
                         ref=review_no, note=f'{kind} queued for moderation')
    return {'id': review_id, 'review_no': review_no,
            'customer_no': customer_no, 'status': 'pending'}


def moderate_review(conn, review_id, action, moderated_by='house', at=None):
    """Approve or reject a queued submission. Only 'approved' rows can
    ever display. Returns the new status."""
    ensure_tables(conn)
    if action not in ('approve', 'reject'):
        raise ValueError("action must be 'approve' or 'reject'")
    status = 'approved' if action == 'approve' else 'rejected'
    cur = conn.cursor()
    cur.execute(
        "UPDATE customer_reviews SET status = ?, moderated_by = ?,"
        " moderated_at = ? WHERE id = ?",
        (status, moderated_by, crm._now_iso(at), review_id))
    conn.commit()
    if cur.rowcount == 0:
        raise ValueError(f'no review with id {review_id}')
    return status


_PUBLIC_COLS = ('review_no', 'customer_no', 'display_name', 'kind',
                'rating', 'title', 'body', 'issue_ref',
                'transaction_ref', 'created_at')


def list_public_reviews(conn, limit=50):
    """The display read: APPROVED submissions only, in display-safe
    shape — the customer's SLV-C number and the issue/transaction
    they named ride the piece; the email never leaves the queue."""
    ensure_tables(conn)
    rows = conn.execute(
        "SELECT review_no, customer_no, display_name, kind, rating,"
        " title, body, issue_ref, transaction_ref, created_at FROM"
        " customer_reviews WHERE status = 'approved'"
        " ORDER BY moderated_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(zip(_PUBLIC_COLS, r)) for r in rows]


def list_pending_reviews(conn, limit=200):
    """The moderation queue read (house side)."""
    ensure_tables(conn)
    cur = conn.execute(
        "SELECT id, review_no, customer_no, email, display_name, kind,"
        " rating, title, body, issue_ref, transaction_ref, status,"
        " created_at FROM customer_reviews WHERE status = 'pending'"
        " ORDER BY id ASC LIMIT ?", (limit,))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


# ---------------------------------------------------------------------
# Referrals — names + emails only (Square-Collects)
# ---------------------------------------------------------------------

def submit_referral(conn, referrer_email=None, referrer_name=None,
                    referred_email=None, referred_name=None, note=None,
                    at=None):
    """Record one referral: who sent it, who it names — names and
    emails only, the note card-guarded. A known referrer's SLV-C
    number is attached and the touch lands on their timeline."""
    ensure_tables(conn)
    crm.ensure_tables(conn)
    referrer_email = (referrer_email or '').strip()
    referred_email = (referred_email or '').strip()
    if not referrer_email or not referred_email:
        raise ValueError('referrer_email and referred_email required')
    referrer_name = _guard((referrer_name or '').strip()) or None
    referred_name = _guard((referred_name or '').strip()) or None
    note = _guard((note or '').strip()) or None

    referrer_subscriber_id = None
    referrer_customer_no = None
    sub = _subscriber_by_email(conn, referrer_email)
    if sub is not None:
        referrer_subscriber_id = sub[0]
        referrer_customer_no = crm.assign_customer_no(
            conn, referrer_subscriber_id)

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO referrals (referrer_subscriber_id,"
        " referrer_customer_no, referrer_name, referrer_email,"
        " referred_name, referred_email, note, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'recorded', ?)",
        (referrer_subscriber_id, referrer_customer_no, referrer_name,
         referrer_email, referred_name, referred_email, note,
         crm._now_iso(at)))
    conn.commit()
    referral_id = cur.lastrowid
    if referrer_subscriber_id is not None:
        crm.record_event(conn, referrer_subscriber_id, 'referral_made',
                         ref=f'referral-{referral_id}',
                         note=f'referred {referred_email}')
    return {'id': referral_id,
            'referrer_customer_no': referrer_customer_no,
            'status': 'recorded'}


def list_referrals(conn, limit=200):
    """House read of the referral book (follow-up works from this)."""
    ensure_tables(conn)
    cur = conn.execute(
        "SELECT id, referrer_customer_no, referrer_name, referrer_email,"
        " referred_name, referred_email, note, status, created_at FROM"
        " referrals ORDER BY id DESC LIMIT ?", (limit,))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]
