#!/usr/bin/env python3
"""One-time passes — James's approval, 2026-12-10 22:30 ET:
"Build the two passes — Starter $1.49 + Standard $4.99, Premium held."

Spec of record: ONE-TIME-PASS-STUDY-2026-12-10.md (the law, the
banks, the draft click-agreement in Part 3) and
PASS-EXCHANGE-DOSSIER-2026-12-10.md (the recommendation built here:
two passes at exchange in abundance, one un-promised extra inside
each pass month, the printed term with the LRH refund practice
running on top of it, non-converters to the reactivation queue).

WHAT THIS MODULE IS
  * PRODUCTS — the pass catalogue as CONFIGURATION. A pass exists
    when its entry is enabled AND its Square payment-link env var is
    set. Premium's entry ships DISABLED (held by James's ruling);
    adding a Premium pass later is a configuration change (enable +
    link), not a rework — the grant/match/lifecycle code is
    kind-agnostic.
  * The entitlement store (passes / pass_intents / pass_reactivation)
    and the grant the Square webhook books when a pass payment lands.
    A pass grant creates NO subscription and NO recurring billing:
    the buyer is a customer (SLV-C number, customer_events history,
    signup attribution — the Numbering + CRM Synchrony law), served
    by the ordinary delivery beat while, and only while, a live pass
    entitlement exists (the beat selections carry the EXISTS guard).
  * The agreement copy (Study 1, Part 3) with its regional variants.
  * The lifecycle: mid-pass bonus extra (exchange in abundance — a
    real serve through the same send choke point as every issue),
    expiry, the conversion offer through the existing doors, and the
    reactivation-queue record for non-converters.

Money: a pass charge books in revenue_ledger + MK-1 recognition
exactly like any charge (the webhook does those writes); the held
pool and its ~120-day graduation are unchanged by the pass.

Japan: the ASCT variant is built (agreement_copy region 'JP') but
the door is DARK — checkout refuses region JP (James's ticket-only
ruling, 2026-12-10 22:31 ET; the ASCT page needs a phone number and
his residual ruling is pending). Nothing in this module sells to JP.

All functions take a DBAPI connection (sqlite3), the customer_crm
discipline — no app imports, safe for standalone scripts and tests.
"""

import json
import os
from datetime import datetime, timedelta, timezone

PASS_DAYS = 30
BONUS_DAY = 14  # the un-promised extra lands mid-pass

# ---------------------------------------------------------------------
# The catalogue — configuration, not code paths. 'enabled' is the
# product decision; the Square link env var is James's hands-on step
# (he creates the links in his Square account; staff never operate
# Square). A door is open only when BOTH are present.
# ---------------------------------------------------------------------
PRODUCTS = {
    'starter': {
        'tier': 'Starter',
        'price': 1.49,
        'cadence': 'weekly',
        'link_env': 'SQUARE_PASS_STARTER_LINK',
        'enabled': True,
    },
    'standard': {
        'tier': 'Standard',
        'price': 4.99,
        'cadence': 'daily',
        'link_env': 'SQUARE_PASS_STANDARD_LINK',
        'enabled': True,
    },
    # HELD by James's ruling (2026-12-10): Premium delivers nothing
    # Standard doesn't yet (TIER-TRUTH F-3), so no Premium pass is
    # built or sold. The entry stays so the pass can be added by
    # configuration — a real Premium extra, an enable, a link —
    # when the tier is real (separate crew, commissioned 22:33 ET).
    'premium': {
        'tier': 'Premium',
        'price': 10.99,
        'cadence': 'daily',
        'link_env': 'SQUARE_PASS_PREMIUM_LINK',
        'enabled': False,
    },
}

# Regions whose buyers check out in a translated variant. Every other
# region code takes the base (English) text.
_REGION_LANG = {'CA-QC': 'fr', 'QC': 'fr', 'ES': 'es', 'JP': 'ja'}


def product(kind):
    return PRODUCTS.get(str(kind or '').strip().lower())


def link_for(kind):
    p = product(kind)
    if not p:
        return None
    return (os.environ.get(p['link_env']) or '').strip() or None


def door_open(kind):
    """A pass door is open only when the product is enabled AND
    James's Square payment link is configured. Until then the
    buttons are inert — nothing about the door pretends otherwise."""
    p = product(kind)
    return bool(p and p['enabled'] and link_for(kind))


def _now_iso(at=None):
    if at is not None:
        return at
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _plus_days(iso, days):
    dt = datetime.strptime(iso[:19], '%Y-%m-%dT%H:%M:%S')
    return (dt + timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


# ---------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------

_TABLES = [
    """CREATE TABLE IF NOT EXISTS passes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subscriber_id INTEGER,
        email TEXT NOT NULL,
        kind TEXT NOT NULL,
        tier TEXT NOT NULL,
        price REAL NOT NULL,
        transaction_id TEXT UNIQUE,
        status TEXT NOT NULL DEFAULT 'active',
        purchased_at TEXT NOT NULL,
        starts_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        region TEXT,
        agreement_variant TEXT,
        agreement_ticked_at TEXT,
        attribution TEXT,
        bonus_served_at TEXT,
        bonus_article_id INTEGER,
        conversion_offered_at TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS pass_intents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL,
        kind TEXT NOT NULL,
        region TEXT,
        agreement_variant TEXT,
        attribution TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        fulfilled_tx TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS pass_reactivation (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        pass_id INTEGER NOT NULL UNIQUE,
        subscriber_id INTEGER,
        email TEXT NOT NULL,
        tier TEXT,
        queued_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',
        note TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
]


def ensure_schema(conn):
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    conn.commit()


# ---------------------------------------------------------------------
# Checkout intent — the agreement page writes this BEFORE the buyer
# goes to Square: the tick, the region, the attribution. The webhook
# fulfils it when the payment lands.
# ---------------------------------------------------------------------

_ATTRIBUTION_KEYS = ('utm_source', 'utm_medium', 'utm_campaign',
                     'ref', 'lane', 'landing_page')


def clean_attribution(data):
    tags = {}
    if isinstance(data, dict):
        for k in _ATTRIBUTION_KEYS:
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                tags[k] = v.strip()[:120]
    return tags


def record_intent(conn, email, kind, region=None, attribution=None):
    """Record one ticked agreement. Returns the intent id."""
    ensure_schema(conn)
    p = product(kind)
    if not p:
        raise ValueError(f'unknown pass kind: {kind}')
    email = (email or '').strip().lower()
    tags = clean_attribution(attribution or {})
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO pass_intents (email, kind, region,"
        " agreement_variant, attribution, status) VALUES"
        " (?, ?, ?, ?, ?, 'pending')",
        (email, kind, region, variant_for(kind, region),
         json.dumps(tags) if tags else None))
    conn.commit()
    return cur.lastrowid


def _pending_intent(conn, email, kind):
    row = conn.execute(
        "SELECT id, region, attribution FROM pass_intents WHERE"
        " email = ? AND kind = ? AND status = 'pending'"
        " ORDER BY id DESC LIMIT 1", (email, kind)).fetchone()
    if row is None:
        return None
    return {'id': row[0], 'region': row[1],
            'attribution': row[2]}


# ---------------------------------------------------------------------
# Webhook matching — the pass's own door in the Square webhook
# (Study 1, Part 3, build note 6): pass money must NEVER ride the
# amount-inference path (_tier_for_amount would read $4.99 as a
# Starter promotion and $1.49 as no tier at all). A payment is a
# pass purchase only when ALL of these hold — fail-closed:
#   * it is a plain payment (no subscription object, no invoice —
#     subscription money rides those, never a payment link);
#   * its amount equals a live pass price to the cent.
# A pending checkout intent for the same email+kind strengthens the
# match (it carries the agreement record); a direct payment on a
# shared link still matches, and the grant flags the missing intent
# on the customer's record rather than refusing money already taken.
# ---------------------------------------------------------------------

def match_purchase(conn, email, amount, has_subscription=False,
                   has_invoice=False):
    if has_subscription or has_invoice or amount is None or not email:
        return None
    ensure_schema(conn)
    for kind, p in PRODUCTS.items():
        if p['enabled'] and abs(float(amount) - p['price']) < 0.005:
            intent = _pending_intent(conn, email.strip().lower(), kind)
            return {'kind': kind, 'product': p, 'intent': intent}
    return None


def find_by_tx(conn, transaction_id):
    if not transaction_id:
        return None
    ensure_schema(conn)
    row = conn.execute(
        "SELECT id, subscriber_id, email, kind, tier, price, status,"
        " transaction_id FROM passes WHERE transaction_id = ?",
        (transaction_id,)).fetchone()
    if row is None:
        return None
    return {'id': row[0], 'subscriber_id': row[1], 'email': row[2],
            'kind': row[3], 'tier': row[4], 'price': row[5],
            'status': row[6], 'transaction_id': row[7]}


def active_pass_for(conn, email):
    ensure_schema(conn)
    row = conn.execute(
        "SELECT id, kind, tier, expires_at FROM passes WHERE"
        " email = ? AND status = 'active'"
        " AND datetime(expires_at) > datetime('now')"
        " ORDER BY expires_at DESC LIMIT 1",
        ((email or '').strip().lower(),)).fetchone()
    if row is None:
        return None
    return {'id': row[0], 'kind': row[1], 'tier': row[2],
            'expires_at': row[3]}


# ---------------------------------------------------------------------
# The grant — booked by the Square webhook on a completed pass
# payment. Idempotent on transaction_id: a re-delivered webhook
# returns the existing pass and writes nothing twice.
# ---------------------------------------------------------------------

def grant_pass(conn, email, kind, amount, transaction_id,
               square_customer_id=None, at=None):
    ensure_schema(conn)
    import customer_crm as crm
    crm.ensure_tables(conn)
    p = product(kind)
    if not p:
        raise ValueError(f'unknown pass kind: {kind}')
    email = (email or '').strip().lower()
    existing = find_by_tx(conn, transaction_id)
    if existing:
        return dict(existing, created=False)

    intent = _pending_intent(conn, email, kind)
    region = intent['region'] if intent else None
    tags = {}
    if intent and intent['attribution']:
        try:
            tags = json.loads(intent['attribution']) or {}
        except Exception:
            tags = {}

    cur = conn.cursor()
    sub = cur.execute(
        "SELECT id, status, plan FROM subscribers WHERE email = ?",
        (email,)).fetchone()
    if sub is None:
        cur.execute(
            "INSERT INTO subscribers (email, plan, status, join_date)"
            " VALUES (?, ?, 'pass', datetime('now'))",
            (email, p['tier']))
        sub_id = cur.lastrowid
        sub_status = 'pass'
    else:
        sub_id, sub_status = sub[0], sub[1]
        if sub_status != 'active':
            # A pass buyer who is not a live subscriber is served
            # under the pass: plan carries the pass tier (the beat's
            # cadence reads it), status marks the row as pass-held so
            # the beat's EXISTS guard owns the serve window. A live
            # subscriber's row is never rewritten by a pass.
            cur.execute(
                "UPDATE subscribers SET plan = ?, status = 'pass',"
                " trial_expires_at = NULL WHERE id = ?",
                (p['tier'], sub_id))
            sub_status = 'pass'
    if square_customer_id:
        cur.execute(
            "UPDATE subscribers SET square_customer_id ="
            " COALESCE(square_customer_id, ?) WHERE id = ?",
            (square_customer_id, sub_id))
    conn.commit()
    customer_no = crm.assign_customer_no(conn, sub_id)

    purchased = _now_iso(at)
    expires = _plus_days(purchased, PASS_DAYS)
    cur.execute(
        "INSERT INTO passes (subscriber_id, email, kind, tier, price,"
        " transaction_id, status, purchased_at, starts_at, expires_at,"
        " region, agreement_variant, agreement_ticked_at, attribution)"
        " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)",
        (sub_id, email, kind, p['tier'], float(amount), transaction_id,
         purchased, purchased, expires, region,
         variant_for(kind, region),
         purchased if intent else None,
         json.dumps(tags) if tags else None))
    pass_id = cur.lastrowid
    conn.commit()

    if intent:
        cur.execute(
            "UPDATE pass_intents SET status = 'fulfilled',"
            " fulfilled_tx = ? WHERE id = ?",
            (transaction_id, intent['id']))
        conn.commit()
    note = (f"{p['tier']} pass · {PASS_DAYS} days · expires {expires}"
            f" · customer {customer_no}")
    if not intent:
        note += (" · NO checkout intent on record (direct payment on"
                 " the Square link) — agreement tick not captured")
    crm.record_event(conn, sub_id, 'pass_purchase', ref=transaction_id,
                     amount=float(amount), note=note, at=purchased)
    if tags:
        crm.record_event(
            conn, sub_id, 'signup_attribution',
            ref=(tags.get('landing_page') or tags.get('utm_source')
                 or 'web'),
            note=' '.join(f'{k}={v}' for k, v in sorted(tags.items())),
            at=purchased)
    cur2 = conn.execute(
        "SELECT * FROM passes WHERE transaction_id = ?",
        (transaction_id,))
    cols = [d[0] for d in cur2.description]
    full = dict(zip(cols, cur2.fetchone()))
    full['created'] = True
    return full


# ---------------------------------------------------------------------
# Refund / dispute consequences — the entitlement ends, the customer
# is stamped closed to further service (the LRH form), exactly as a
# subscription refund stamps it. Called from the webhook's refund
# and dispute branches and from the refund queue's effects leg.
# ---------------------------------------------------------------------

def _stamp_closed_to_service(conn, pass_row, at, event_type, note):
    import customer_crm as crm
    sub_id = pass_row.get('subscriber_id')
    if sub_id is None:
        return
    try:
        conn.execute(
            "UPDATE subscribers SET closed_to_service_at = ?"
            " WHERE id = ? AND closed_to_service_at IS NULL",
            (at, sub_id))
        conn.commit()
    except Exception:
        pass  # column absent in a bare book — the stamp is additive
    crm.record_event(conn, sub_id, event_type,
                     ref=pass_row.get('transaction_id'),
                     amount=pass_row.get('price'), note=note, at=at)
    crm.record_event(
        conn, sub_id, 'closed_to_further_service',
        ref=pass_row.get('transaction_id'),
        amount=pass_row.get('price'),
        note='refundee closed to further service (LRH refund policy;'
             ' no re-sale) — a re-signup by this customer must be'
             ' flagged, not silently accepted', at=at)


def apply_refund(conn, pass_row, at=None):
    """Mark a pass refunded (full refund). Returns True when this
    call made the transition (idempotent — a second call is a no-op)."""
    ensure_schema(conn)
    at = _now_iso(at)
    if _fresh_status(conn, pass_row['id']) not in ('active', 'expired'):
        return False
    conn.execute(
        "UPDATE passes SET status = 'refunded' WHERE id = ?",
        (pass_row['id'],))
    conn.commit()
    _stamp_closed_to_service(
        conn, pass_row, at, 'pass_refunded',
        f"{pass_row['tier']} pass refunded in full — entitlement"
        " ended at once (LRH refund form)")
    return True


def _fresh_status(conn, pass_id):
    row = conn.execute("SELECT status FROM passes WHERE id = ?",
                       (pass_id,)).fetchone()
    return row[0] if row else None


def mark_refunded_status(conn, pass_row):
    """Status flip ONLY — for callers (the refund queue's effects
    leg) that already write the ledger fact, the timeline events,
    and the closure stamp themselves. Returns True on transition.
    The status is re-read from the DB — a caller's stale row can
    never re-transition an already-closed pass."""
    ensure_schema(conn)
    if _fresh_status(conn, pass_row['id']) not in ('active', 'expired'):
        return False
    conn.execute(
        "UPDATE passes SET status = 'refunded' WHERE id = ?",
        (pass_row['id'],))
    conn.commit()
    return True


def apply_dispute_lost(conn, pass_row, at=None):
    """A lost dispute on a pass payment revokes the entitlement and
    stamps the customer closed to further service, exactly as a
    refund does (the money left through the bank's door instead)."""
    ensure_schema(conn)
    at = _now_iso(at)
    if _fresh_status(conn, pass_row['id']) != 'active':
        return False
    conn.execute(
        "UPDATE passes SET status = 'revoked' WHERE id = ?",
        (pass_row['id'],))
    conn.commit()
    _stamp_closed_to_service(
        conn, pass_row, at, 'pass_dispute_lost',
        f"{pass_row['tier']} pass revoked — dispute lost;"
        " entitlement ended at once")
    return True


def subscriber_status_after_pass_end(conn, subscriber_id):
    """When a subscriber row is pass-held (status='pass'), its serve
    window is the live pass. When no live pass and no subscription
    remains, the row leaves the beat: callers set the end status."""
    row = conn.execute(
        "SELECT COUNT(1) FROM passes WHERE subscriber_id = ?"
        " AND status = 'active'"
        " AND datetime(expires_at) > datetime('now')",
        (subscriber_id,)).fetchone()
    return int(row[0]) if row else 0


# ---------------------------------------------------------------------
# Lifecycle — expiry, the conversion offer, the reactivation queue,
# and the mid-pass bonus extra. Driven daily by the scheduler
# (app._scheduled_pass_lifecycle) with the house send path injected;
# tests drive it with fakes. send_fn(email, subject, html) -> bool;
# bonus_send_fn(email, topic, article_row) -> bool.
# ---------------------------------------------------------------------

def expire_due(conn, at=None):
    """Expire every active pass whose window has closed. Writes the
    timeline events, queues non-converters for reactivation, and
    moves pass-held subscriber rows off the beat. Returns the list
    of newly expired pass dicts (for the conversion offers)."""
    ensure_schema(conn)
    import customer_crm as crm
    at = _now_iso(at)
    rows = conn.execute(
        "SELECT id, subscriber_id, email, kind, tier, price,"
        " transaction_id FROM passes WHERE status = 'active'"
        " AND datetime(expires_at) <= datetime(?)",
        (at.replace('T', ' ').replace('Z', ''),)).fetchall()
    expired = []
    for r in rows:
        p = {'id': r[0], 'subscriber_id': r[1], 'email': r[2],
             'kind': r[3], 'tier': r[4], 'price': r[5],
             'transaction_id': r[6]}
        conn.execute(
            "UPDATE passes SET status = 'expired' WHERE id = ?",
            (p['id'],))
        conn.commit()
        if p['subscriber_id'] is not None:
            crm.record_event(
                conn, p['subscriber_id'], 'pass_expired',
                ref=p['transaction_id'], amount=p['price'],
                note=f"{p['tier']} pass ended after {PASS_DAYS} days"
                     " — nothing renewed, nothing charged", at=at)
        conn.execute(
            "INSERT OR IGNORE INTO pass_reactivation (pass_id,"
            " subscriber_id, email, tier, queued_at, status, note)"
            " VALUES (?, ?, ?, ?, ?, 'queued', ?)",
            (p['id'], p['subscriber_id'], p['email'], p['tier'], at,
             'pass ended without conversion — scheduled touches'
             ' (Cardone follow-up discipline, house-filtered)'))
        conn.commit()
        if p['subscriber_id'] is not None:
            crm.record_event(
                conn, p['subscriber_id'], 'reactivation_queued',
                ref=p['transaction_id'],
                note='non-converter queued for reactivation touches',
                at=at)
            sub = conn.execute(
                "SELECT status FROM subscribers WHERE id = ?",
                (p['subscriber_id'],)).fetchone()
            if sub and sub[0] == 'pass' and \
                    subscriber_status_after_pass_end(
                        conn, p['subscriber_id']) == 0:
                conn.execute(
                    "UPDATE subscribers SET status = 'pass_expired'"
                    " WHERE id = ?", (p['subscriber_id'],))
                conn.commit()
        expired.append(p)
    return expired


def due_bonuses(conn, at=None):
    """Active passes at/past the mid-pass day whose un-promised
    extra has not been served yet."""
    ensure_schema(conn)
    at = _now_iso(at)
    rows = conn.execute(
        "SELECT id, subscriber_id, email, kind, tier FROM passes"
        " WHERE status = 'active' AND bonus_served_at IS NULL"
        " AND datetime(starts_at, '+%d days') <= datetime(?)"
        " AND datetime(expires_at) > datetime(?)" % BONUS_DAY,
        (at.replace('T', ' ').replace('Z', ''),
         at.replace('T', ' ').replace('Z', ''))).fetchall()
    return [{'id': r[0], 'subscriber_id': r[1], 'email': r[2],
             'kind': r[3], 'tier': r[4]} for r in rows]


def run_lifecycle(conn, send_fn=None, bonus_send_fn=None,
                  claim_fn=None, release_fn=None, at=None):
    """One lifecycle pass. Expiry first (with conversion offers
    through the existing doors), then the mid-pass bonus extras.
    Every send goes through the injected house send path, so the
    duplicate / likeness / suppression gates apply to pass serves
    exactly as they apply to subscriber serves."""
    ensure_schema(conn)
    import customer_crm as crm
    at = _now_iso(at)
    report = {'expired': 0, 'conversion_offers': 0,
              'bonuses_sent': 0, 'bonuses_no_stock': 0,
              'bonuses_failed': 0}

    expired = expire_due(conn, at=at)
    report['expired'] = len(expired)
    for p in expired:
        offered = False
        if send_fn is not None:
            try:
                offered = bool(send_fn(
                    p['email'],
                    f"Your {p['tier']} pass has ended — Silvius",
                    conversion_offer_html(p['tier'])))
            except Exception:
                offered = False
        conn.execute(
            "UPDATE passes SET conversion_offered_at = ?"
            " WHERE id = ?", (at, p['id']))
        conn.commit()
        if p['subscriber_id'] is not None:
            crm.record_event(
                conn, p['subscriber_id'], 'conversion_offer',
                ref=p['transaction_id'],
                note=f"pass ended; offered the {p['tier']}"
                     " subscription through the existing doors"
                     f" (sent={offered})", at=at)
        if offered:
            report['conversion_offers'] += 1

    if bonus_send_fn is not None and claim_fn is not None:
        for p in due_bonuses(conn, at=at):
            topic = 'General'
            if p['subscriber_id'] is not None:
                trow = conn.execute(
                    "SELECT topic_preference FROM subscribers"
                    " WHERE id = ?", (p['subscriber_id'],)).fetchone()
                if trow and trow[0]:
                    topic = trow[0]
            row = claim_fn(topic, True)
            if not row:
                report['bonuses_no_stock'] += 1
                continue
            article_id = row.get('id') if hasattr(row, 'get') \
                else row[0]
            try:
                ok = bool(bonus_send_fn(p['email'], topic, row))
            except Exception:
                ok = False
            if ok:
                conn.execute(
                    "UPDATE passes SET bonus_served_at = ?,"
                    " bonus_article_id = ? WHERE id = ?",
                    (at, article_id, p['id']))
                conn.commit()
                if p['subscriber_id'] is not None:
                    crm.record_event(
                        conn, p['subscriber_id'], 'pass_bonus_served',
                        note=f"un-promised extra served mid-pass"
                             f" (article {article_id}) — exchange"
                             " in abundance, never promised on the"
                             " page", at=at)
                report['bonuses_sent'] += 1
            else:
                if release_fn is not None and article_id:
                    try:
                        release_fn(article_id)
                    except Exception:
                        pass
                report['bonuses_failed'] += 1
    return report


# ---------------------------------------------------------------------
# The agreement copy — Study 1, Part 3, verbatim in substance, with
# the fills applied per pass. One base text; the variants named in
# the study: UK/IE/EU tick (carried by the base tick's own words),
# Quebec French + s.54.4 disclosure block, Canada disclosure block,
# Spain Spanish, Japan ASCT (door dark), Australia (the
# faulty-content sentence travels inside the change-of-mind
# paragraph — it is never separated from it in any variant).
# ---------------------------------------------------------------------

def variant_for(kind, region):
    region = (region or 'US').upper()
    lang = _REGION_LANG.get(region, 'en')
    return f"{region.lower()}-{lang}"


def _fills(kind):
    p = product(kind)
    return {
        'tier': p['tier'],
        'price': f"{p['price']:.2f}",
        'cadence': p['cadence'],
        'days': PASS_DAYS,
    }


_EN = {
    'title': 'Before you pay — please read this and tick the box',
    'buying': ('<strong>What you are buying.</strong> A one-time pass'
               ' to the Silvius newsletter: <strong>{days} days</'
               'strong> of the <strong>{tier}</strong> letter,'
               ' starting today.'),
    'price': ('<strong>The price.</strong> <strong>${price} — once.</'
              'strong> That is the whole price. This is <strong>not</'
              'strong> a subscription. There is no renewal, and'
              ' nothing will ever be charged to your card again for'
              ' this pass. When the pass ends, it simply ends. If you'
              ' later want to join as a subscriber, that is a separate'
              ' choice, made by you, separately.'),
    'payment': ('<strong>Payment.</strong> Square, our payment'
                ' processor, charges your card. We never see or store'
                ' your card number.'),
    'delivery': ('<strong>Delivery starts right away.</strong> Your'
                 ' first letter arrives by email as soon as your'
                 ' payment goes through, and the rest follow on the'
                 ' <strong>{cadence}</strong> schedule for the whole'
                 ' pass period.'),
    'mind': ('<strong>Changed your mind.</strong> Because delivery'
             ' starts immediately and a sent letter cannot be'
             ' un-sent, this pass is <strong>not refundable for a'
             ' change of mind</strong> once your first letter has'
             ' been delivered. If a letter never arrives, or what'
             ' arrives is not what was described here, contact us —'
             ' we will put it right, including a refund where the law'
             ' requires one. <strong>Nothing on this page takes away'
             ' any right the law gives you over faulty or'
             ' misdescribed content.</strong>'),
    'tick': ('<strong>I understand and agree:</strong> this is a'
             ' one-time payment of ${price} with no renewal and no'
             ' further charges; delivery starts immediately; and'
             ' where the law gives me a change-of-mind cancellation'
             ' right, starting delivery immediately means I lose'
             ' that right. My legal rights if the content is faulty'
             ' or not as described stay exactly as they are.'),
    'disclosure': ('<strong>Seller disclosure.</strong> Merchant:'
                   ' FARLAND AND SON INC., {address}. Description: a'
                   ' one-time {days}-day pass to the Silvius'
                   ' newsletter ({tier} letter, {cadence}). Total'
                   ' price: ${price} USD. Payment: by card, processed'
                   ' by Square at the time of purchase. Delivery: by'
                   ' email, immediately after payment, then on the'
                   ' {cadence} schedule. Cancellation and refunds: no'
                   ' refund for a change of mind after the first'
                   ' delivery; your legal rights over faulty or'
                   ' misdescribed content are preserved.'),
}

_FR = {
    'title': 'Avant de payer — veuillez lire ceci et cocher la case',
    'buying': ('<strong>Ce que vous achetez.</strong> Un'
               ' laissez-passer unique pour l\u2019infolettre'
               ' Silvius : <strong>{days} jours</strong> de la lettre'
               ' <strong>{tier}</strong>, à compter d\u2019aujourd\u2019hui.'),
    'price': ('<strong>Le prix.</strong> <strong>{price} $ US — une'
              ' seule fois.</strong> C\u2019est le prix total. Ce'
              ' n\u2019est <strong>pas</strong> un abonnement. Il'
              ' n\u2019y a aucun renouvellement, et aucun autre'
              ' montant ne sera jamais porté à votre carte pour ce'
              ' laissez-passer. À la fin du laissez-passer, il prend'
              ' simplement fin. Si vous souhaitez plus tard devenir'
              ' abonné, ce sera un choix distinct, fait par vous,'
              ' séparément.'),
    'payment': ('<strong>Paiement.</strong> Square, notre processeur'
                ' de paiement, débite votre carte. Nous ne voyons ni'
                ' ne conservons jamais votre numéro de carte.'),
    'delivery': ('<strong>La livraison commence tout de suite.</'
                 'strong> Votre première lettre arrive par courriel'
                 ' dès que votre paiement est confirmé, et les'
                 ' suivantes suivent le calendrier <strong>{cadence}'
                 '</strong> pendant toute la durée du'
                 ' laissez-passer.'),
    'mind': ('<strong>Vous avez changé d\u2019idée.</strong> Comme'
             ' la livraison commence immédiatement et qu\u2019une'
             ' lettre envoyée ne peut pas être désenvoyée, ce'
             ' laissez-passer n\u2019est <strong>pas remboursable'
             ' en cas de changement d\u2019idée</strong> une fois'
             ' votre première lettre livrée. Si une lettre'
             ' n\u2019arrive jamais, ou si ce qui arrive ne'
             ' correspond pas à ce qui est décrit ici,'
             ' contactez-nous — nous corrigerons la situation, y'
             ' compris par un remboursement lorsque la loi'
             ' l\u2019exige. <strong>Rien sur cette page ne vous'
             ' enlève un droit que la loi vous donne quant à un'
             ' contenu défectueux ou mal décrit.</strong>'),
    'tick': ('<strong>Je comprends et j\u2019accepte :</strong> il'
             ' s\u2019agit d\u2019un paiement unique de {price} $'
             ' US sans renouvellement ni frais supplémentaires; la'
             ' livraison commence immédiatement; et là où la loi me'
             ' donne un droit d\u2019annulation pour changement'
             ' d\u2019idée, le fait de commencer la livraison'
             ' immédiatement signifie que je perds ce droit. Mes'
             ' droits légaux si le contenu est défectueux ou non'
             ' conforme à la description demeurent exactement les'
             ' mêmes.'),
    'disclosure': ('<strong>Divulgation (Loi sur la protection du'
                   ' consommateur, art. 54.4).</strong> Commerçant :'
                   ' FARLAND AND SON INC., {address}. Description :'
                   ' laissez-passer unique de {days} jours pour'
                   ' l\u2019infolettre Silvius (lettre {tier},'
                   ' {cadence}). Prix total : {price} $ US. Paiement'
                   ' : par carte, traité par Square au moment de'
                   ' l\u2019achat. Livraison : par courriel,'
                   ' immédiatement après le paiement, puis selon le'
                   ' calendrier {cadence}. Annulation et'
                   ' remboursement : aucun remboursement en cas de'
                   ' changement d\u2019idée après la première'
                   ' livraison; les droits légaux quant au contenu'
                   ' défectueux ou non conforme sont préservés.'),
}

_ES = {
    'title': 'Antes de pagar — lea esto y marque la casilla',
    'buying': ('<strong>Lo que está comprando.</strong> Un pase único'
               ' para el boletín de Silvius: <strong>{days} días</'
               'strong> de la carta <strong>{tier}</strong>, a'
               ' partir de hoy.'),
    'price': ('<strong>El precio.</strong> <strong>{price} $ — una'
              ' sola vez.</strong> Ese es el precio completo. Esto'
              ' <strong>no</strong> es una suscripción. No hay'
              ' renovación, y nunca se hará ningún otro cargo a su'
              ' tarjeta por este pase. Cuando el pase termina,'
              ' simplemente termina. Si más adelante quiere unirse'
              ' como suscriptor, será una decisión separada, tomada'
              ' por usted, por separado.'),
    'payment': ('<strong>Pago.</strong> Square, nuestro procesador'
                ' de pagos, realiza el cargo a su tarjeta. Nunca'
                ' vemos ni almacenamos el número de su tarjeta.'),
    'delivery': ('<strong>La entrega empieza de inmediato.</strong>'
                 ' Su primera carta llega por correo electrónico en'
                 ' cuanto se confirma el pago, y las siguientes'
                 ' llegan con la periodicidad <strong>{cadence}</'
                 'strong> durante todo el período del pase.'),
    'mind': ('<strong>Si cambia de opinión.</strong> Como la entrega'
             ' empieza de inmediato y una carta enviada no puede'
             ' desenviarse, este pase <strong>no es reembolsable'
             ' por cambio de opinión</strong> una vez entregada su'
             ' primera carta. Si una carta no llega nunca, o lo que'
             ' llega no es lo descrito aquí, contáctenos: lo'
             ' corregiremos, incluido un reembolso cuando la ley lo'
             ' exija. <strong>Nada en esta página le quita ningún'
             ' derecho que la ley le otorgue sobre contenido'
             ' defectuoso o mal descrito.</strong>'),
    'tick': ('<strong>Entiendo y acepto:</strong> se trata de un'
             ' pago único de {price} $ sin renovación ni cargos'
             ' posteriores; la entrega comienza de inmediato; y'
             ' donde la ley me conceda un derecho de cancelación por'
             ' cambio de opinión, iniciar la entrega de inmediato'
             ' significa que pierdo ese derecho. Mis derechos'
             ' legales si el contenido es defectuoso o no se ajusta'
             ' a lo descrito quedan exactamente como están.'),
    'disclosure': ('<strong>Información del vendedor.</strong>'
                   ' Comerciante: FARLAND AND SON INC., {address}.'
                   ' Descripción: pase único de {days} días para el'
                   ' boletín de Silvius (carta {tier}, {cadence}).'
                   ' Precio total: {price} $ USD. Pago: con tarjeta,'
                   ' procesado por Square en el momento de la'
                   ' compra. Entrega: por correo electrónico,'
                   ' inmediatamente después del pago y después con'
                   ' la periodicidad {cadence}. Cancelación y'
                   ' reembolsos: sin reembolso por cambio de opinión'
                   ' tras la primera entrega; se preservan sus'
                   ' derechos legales sobre contenido defectuoso o'
                   ' mal descrito.'),
}

_CADENCE_WORD = {
    'en': {'weekly': 'weekly', 'daily': 'daily'},
    'fr': {'weekly': 'hebdomadaire', 'daily': 'quotidien'},
    'es': {'weekly': 'semanal', 'daily': 'diaria'},
}


def agreement_copy(kind, region='US'):
    """The buyer-facing agreement for one pass + region, as a dict:
    {lang, title, paragraphs[], tick, disclosure|None, dark}.
    Region JP returns the ASCT variant with dark=True — the page is
    built, the door is not open (see module docstring)."""
    p = product(kind)
    region = (region or 'US').upper()
    if region == 'JP':
        return _japan_copy(kind)
    lang = _REGION_LANG.get(region, 'en')
    src = {'en': _EN, 'fr': _FR, 'es': _ES}[lang]
    f = _fills(kind)
    f['cadence'] = _CADENCE_WORD[lang][p['cadence']]
    # The s.54.4 block must carry the merchant address: the
    # config-sourced postal address, with the address of record
    # (Study 1, Part 3, variant 2) as the fallback when the env
    # value is unset.
    address = (os.environ.get('FOOTER_POSTAL_ADDRESS') or '').strip() \
        or '2006 Ridgeline Road, Clearwater, FL 33755'
    disclosure = None
    if region in ('CA', 'CA-QC', 'QC'):
        disclosure = src['disclosure'].format(address=address, **f)
    return {
        'lang': lang,
        'title': src['title'].format(**f),
        'paragraphs': [src[k].format(**f) for k in
                       ('buying', 'price', 'payment', 'delivery',
                        'mind')],
        'tick': src['tick'].format(**f),
        'disclosure': disclosure,
        'dark': False,
    }


def _japan_copy(kind):
    """The ASCT page variant — BUILT, DOOR DARK. Japan's disclosure
    requires a reliably reached phone number (ASCT Art. 11); James
    ruled ticket-only (2026-12-10 22:31 ET) and his residual ruling
    on the number is pending, so passes are not sold to Japan. The
    page states that plainly, in Japanese, and carries the return
    line in the CAA commentary's own form, beside the price, exactly
    where it will sit when the door opens."""
    p = product(kind)
    return {
        'lang': 'ja',
        'title': '特定商取引法に基づく表示(準備中)',
        'paragraphs': [
            '<strong>販売業者:</strong> FARLAND AND SON INC.'
            '(Silvius World)',
            '<strong>所在地:</strong> 2006 Ridgeline Road,'
            ' Clearwater, FL 33755, USA',
            '<strong>販売価格:</strong> ${:.2f}(米国ドル) — '
            '{}日間のワンタイムパス({}レター)。'
            'サブスクリプションではありません。'.format(
                p['price'], PASS_DAYS, p['tier']),
            '<strong>返品について:</strong> '
            '商品の性質上、購入後の返品・キャンセルは'
            'お受けできません。',
            '<strong>支払時期・方法:</strong> '
            'クレジットカード(Square決済)。支払い完了直後に'
            '利用可能になります。',
            '<strong>現在の状態:</strong> '
            '日本向けのパス販売はまだ開始していません。'
            '電話番号を含む特定商取引法に基づく表示は、'
            '販売開始時に本ページに掲載します。'
            'お問い合わせはサポートチケットのみで'
            '受け付けています。',
        ],
        'tick': None,
        'disclosure': None,
        'dark': True,
    }


def confirmation_email_html(pass_row):
    """The durable-medium copy of the agreement (UK/IE/EU/Quebec all
    require the agreement — consent and acknowledgement included —
    to reach the buyer in a form they can keep). Sent best-effort
    right after the grant; the passes row is the house's own record
    regardless of the send."""
    copy = agreement_copy(pass_row['kind'],
                          pass_row.get('region') or 'US')
    body = ''.join(f'<p>{para}</p>' for para in copy['paragraphs'])
    tick = (f"<p><em>{copy['tick']}</em></p>" if copy['tick'] else '')
    disc = (f"<p>{copy['disclosure']}</p>" if copy['disclosure']
            else '')
    return (
        '<html><body style="margin:0;padding:24px;background:#0b0f19;'
        'font-family:Arial,sans-serif;color:#e2e8f0;">'
        '<div style="max-width:600px;margin:0 auto;">'
        f"<h2 style='color:#f59e0b;'>Your {pass_row['tier']} pass"
        ' — the agreement, for your records</h2>'
        f"<p>Pass: <strong>{pass_row['tier']}</strong> · Price paid:"
        f" <strong>${pass_row['price']:.2f}</strong> · Period:"
        f" {pass_row['starts_at'][:10]} to"
        f" {pass_row['expires_at'][:10]} · Transaction:"
        f" {pass_row['transaction_id']}</p>"
        '<p>Keep this email — it is your copy of the agreement you'
        ' ticked before paying.</p>'
        f'{body}{tick}{disc}'
        '<p style="color:#94a3b8;font-size:12px;">Silvius Editorial'
        ' / J. Farland — Silvius World. Briefings are curated and'
        ' produced with AI systems, published under the Farland'
        ' editorial name.</p>'
        '</div></body></html>')


def conversion_offer_html(tier):
    """The expiry offer — through the existing doors only (the
    /sales page and its standing trial + Square subscription
    links). No new rail, no new promise."""
    return (
        '<html><body style="margin:0;padding:24px;background:#0b0f19;'
        'font-family:Arial,sans-serif;color:#e2e8f0;">'
        '<div style="max-width:600px;margin:0 auto;">'
        f"<h2 style='color:#f59e0b;'>Your {tier} pass has ended</h2>"
        '<p>Your 30 days are complete. Nothing has renewed and'
        ' nothing further will be charged — the pass simply ends,'
        ' exactly as agreed.</p>'
        f'<p>If the letter earned a place in your day, the {tier}'
        ' subscription continues it — same letter, same schedule,'
        ' billed monthly through Square, and you can start from'
        ' the free trial door if you prefer:</p>'
        '<p><a href="https://silvius.world/sales"'
        ' style="display:inline-block;background:#d97706;'
        'color:#fff;padding:14px 20px;text-decoration:none;'
        'font-weight:bold;border-radius:6px;">See the plans</a></p>'
        '<p style="color:#94a3b8;font-size:12px;">Silvius Editorial'
        ' / J. Farland — Silvius World. Briefings are curated and'
        ' produced with AI systems, published under the Farland'
        ' editorial name.</p>'
        '</div></body></html>')
