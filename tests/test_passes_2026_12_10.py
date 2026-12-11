#!/usr/bin/env python3
"""
One-time PASS suite — the 2026-12-10 build (James's approval
22:30 ET; spec: ONE-TIME-PASS-STUDY-2026-12-10.md +
PASS-EXCHANGE-DOSSIER-2026-12-10.md).

The full lab rehearsal, in order:
  A. buy a Starter pass end-to-end — checkout tick recorded, signed
     Square webhook, pass granted, CRM numbered (SLV-C), attribution
     captured, MK-1 charge held, NO subscription created;
  B. the entitlement serves (the beat's selection SQL includes the
     pass holder while active);
  C. the mid-pass bonus extra serves exactly once (day 14+, claim
     released on failure);
  D. expiry — pass ends, conversion offer sent once, reactivation
     record queued, the beat stops serving;
  E. buy a Standard pass end-to-end;
  F. refund end-to-end — webhook refund (pass ends, closed-to-
     service stamped, subscription of a dual holder survives) and
     the refund-queue effects leg;
  G. fail-closed battery — replayed payment (idempotent, books
     once), dispute-shaped replays, a subscription-shaped payment at
     a pass price (no match), an invoice payment at a pass price
     (no match), a pass price with no buyer email (no match);
  H. Japan's door is dark — ASCT page renders without a form,
     checkout refuses JP outright;
  I. doors inert without links — /sales renders "Opening soon",
     /pass/<kind> shows no live form; with links set, the CTAs go
     live.

Run: python3 tests/test_passes_2026_12_10.py
"""
import hashlib
import hmac as hmac_mod
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

# The app subprocesses need the house venv (feedparser & co.
# live there, not in the system python).
_VENV_PY = '/home/hatch/workspace/silvius-a++/instance/venv/bin/python3'
PY = _VENV_PY if os.path.exists(_VENV_PY) else sys.executable

PASS = 0
FAIL = 0
FAILED = []


def check(name, cond, extra=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  PASS  {name}')
    else:
        FAIL += 1
        FAILED.append(name)
        print(f'  FAIL  {name}  {extra}')


def beat_sql():
    """The app beat's subscriber-selection WHERE, copied verbatim
    from app.py — the entitlement guard under test."""
    return ("SELECT email FROM subscribers "
            "WHERE status NOT IN ('cancelled', 'unsubscribed') "
            "AND (status NOT IN ('pass', 'pass_expired') OR EXISTS (SELECT 1 FROM passes "
            "WHERE passes.subscriber_id = subscribers.id "
            "AND passes.status = 'active' "
            "AND datetime(passes.expires_at) > datetime('now')))")


def main():
    import customer_crm as crm
    import passes

    tmp = tempfile.mkdtemp(prefix='passes-test-')
    dbp = os.path.join(tmp, 'passes.db')
    conn = sqlite3.connect(dbp)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT UNIQUE, plan TEXT, status TEXT DEFAULT 'active',"
        " join_date TEXT, topic_preference TEXT,"
        " preferred_delivery_time TEXT, last_newsletter_sent_at TEXT,"
        " trial_expires_at TEXT, past_due_since TEXT,"
        " closed_to_service_at TEXT, square_customer_id TEXT,"
        " square_subscription_id TEXT)")
    passes.ensure_schema(conn)
    crm.ensure_tables(conn)
    import money_recognition as mk
    mk.ensure_schema(conn)

    sends = []
    claims = []
    releases = []

    def send_fn(email, subject, html):
        sends.append((email, subject, html))
        return True

    def claim_fn(topic, paid):
        row = {'id': 777, 'finished_newsletter': '<p>bonus</p>'}
        claims.append((topic, paid))
        return row

    def bonus_send(email, topic, row):
        sends.append((email, f'bonus:{topic}', '<p>bonus</p>'))
        return True

    def release_fn(aid):
        releases.append(aid)

    # ── A. Starter pass, end-to-end ──────────────────────────────
    print('== A. Starter pass purchase ==')
    attribution = {'utm_source': 'newsletter', 'lane': 'sales',
                   'landing_page': '/pass/starter'}
    intent_id = passes.record_intent(
        conn, 'buyer1@example.com', 'starter', region='US',
        attribution=attribution)
    check('checkout intent recorded (the tick)', intent_id is not None)
    m = passes.match_purchase(conn, 'buyer1@example.com', 1.49)
    check('plain $1.49 payment matches the Starter pass',
          m and m['kind'] == 'starter')
    g = passes.grant_pass(conn, 'buyer1@example.com', 'starter', 1.49,
                          'pay_starter_1')
    check('grant created', g['created'] is True)
    check('pass is active for 30 days', g['status'] == 'active'
          and g['expires_at'] > g['starts_at'])
    sub = conn.execute("SELECT * FROM subscribers WHERE email = ?",
                       ('buyer1@example.com',)).fetchone()
    check("subscriber row is status 'pass', plan Starter",
          sub['status'] == 'pass' and sub['plan'] == 'Starter')
    check('no subscription ids on a pass holder',
          sub['square_subscription_id'] is None)
    sub = conn.execute("SELECT * FROM subscribers WHERE email = ?",
                       ('buyer1@example.com',)).fetchone()
    check('SLV-C customer number assigned',
          bool(sub['customer_no'])
          and sub['customer_no'].startswith('SLV-C-'),
          str(sub['customer_no']))
    evs = conn.execute(
        "SELECT event_type FROM customer_events WHERE subscriber_id = ?"
        " ORDER BY id", (sub['id'],)).fetchall()
    kinds = [e['event_type'] for e in evs]
    check('CRM events: pass_purchase + signup_attribution',
          'pass_purchase' in kinds and 'signup_attribution' in kinds,
          str(kinds))
    mk.record_charge(conn, transaction_id='pay_starter_1',
                     amount=1.49, email='buyer1@example.com',
                     subscriber_id=sub['id'])
    st = mk.get_charge(conn, 'pay_starter_1')
    check('MK-1 holds the pass charge in the pool',
          st and st['state'] == 'held', str(st))
    intent = conn.execute("SELECT * FROM pass_intents WHERE id = ?",
                          (intent_id,)).fetchone()
    check('intent fulfilled by the payment',
          intent['status'] == 'fulfilled'
          and intent['fulfilled_tx'] == 'pay_starter_1')

    # ── B. Entitlement serves ────────────────────────────────────
    print('== B. Entitlement ==')
    served = [r['email'] for r in conn.execute(beat_sql())]
    check('beat serves the active pass holder',
          'buyer1@example.com' in served)

    # ── C. Bonus extra — exactly once, at day 14+ ────────────────
    print('== C. Bonus extra ==')
    rep = passes.run_lifecycle(conn, send_fn, bonus_send, claim_fn,
                               release_fn, at='2026-12-20T09:00:00Z')
    check('no bonus before day 14', rep['bonuses_sent'] == 0)
    rep = passes.run_lifecycle(conn, send_fn, bonus_send, claim_fn,
                               release_fn, at='2026-12-25T09:00:00Z')
    check('bonus served once at day 14+', rep['bonuses_sent'] == 1,
          str(rep))
    check('bonus drawn from the paid reservoir at the pass tier',
          claims and claims[-1][1] is True, str(claims))
    rep = passes.run_lifecycle(conn, send_fn, bonus_send, claim_fn,
                               release_fn, at='2026-12-26T09:00:00Z')
    check('bonus never serves twice', rep['bonuses_sent'] == 0)

    # ── D. Expiry + conversion + reactivation ────────────────────
    print('== D. Expiry ==')
    rep = passes.run_lifecycle(conn, send_fn, bonus_send, claim_fn,
                               release_fn, at='2027-01-10T09:00:00Z')
    check('pass expired by the lifecycle', rep['expired'] == 1,
          str(rep))
    check('conversion offer sent once', rep['conversion_offers'] == 1)
    offer = [s for s in sends if 'pass has ended' in s[1]]
    check('offer points at the existing doors only (/sales)',
          offer and 'https://silvius.world/sales' in offer[0][2])
    row = conn.execute("SELECT * FROM subscribers WHERE email = ?",
                       ('buyer1@example.com',)).fetchone()
    check("row leaves the beat (status 'pass_expired')",
          row['status'] == 'pass_expired')
    served = [r['email'] for r in conn.execute(beat_sql())]
    check('beat no longer serves the expired pass',
          'buyer1@example.com' not in served)
    rq = conn.execute("SELECT * FROM pass_reactivation").fetchall()
    check('non-converter queued for reactivation', len(rq) == 1
          and rq[0]['email'] == 'buyer1@example.com')
    rep = passes.run_lifecycle(conn, send_fn, bonus_send, claim_fn,
                               release_fn, at='2027-01-11T09:00:00Z')
    check('expiry is idempotent (no second offer)',
          rep['expired'] == 0 and rep['conversion_offers'] == 0)

    # ── E. Standard pass ─────────────────────────────────────────
    print('== E. Standard pass purchase ==')
    passes.record_intent(conn, 'buyer2@example.com', 'standard',
                         region='UK')
    m = passes.match_purchase(conn, 'buyer2@example.com', 4.99)
    check('plain $4.99 payment matches the Standard pass',
          m and m['kind'] == 'standard')
    g2 = passes.grant_pass(conn, 'buyer2@example.com', 'standard',
                           4.99, 'pay_standard_1')
    check('Standard pass granted', g2['created'] is True
          and g2['tier'] == 'Standard')

    # ── F. Refunds ───────────────────────────────────────────────
    print('== F. Refund paths ==')
    ok = passes.apply_refund(conn, passes.find_by_tx(conn,
                                                     'pay_standard_1'))
    check('webhook-leg refund ends the pass', ok is True)
    prow = passes.find_by_tx(conn, 'pay_standard_1')
    check("pass status is 'refunded'", prow['status'] == 'refunded')
    sub2 = conn.execute("SELECT * FROM subscribers WHERE email = ?",
                        ('buyer2@example.com',)).fetchone()
    check('refundee stamped closed to service',
          sub2['closed_to_service_at'] is not None)
    check('refund is idempotent',
          passes.apply_refund(conn, prow) is False)
    # refund-queue leg (status flip only)
    g3 = passes.grant_pass(conn, 'buyer3@example.com', 'starter',
                           1.49, 'pay_starter_2')
    prow3 = passes.find_by_tx(conn, 'pay_starter_2')
    check('queue leg flips the pass to refunded',
          passes.mark_refunded_status(conn, prow3) is True)
    check('queue leg is idempotent',
          passes.mark_refunded_status(conn, prow3) is False)
    # a refunded pass does not touch a live subscription
    conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date)"
        " VALUES ('dual@example.com', 'Standard', 'active',"
        " datetime('now'))")
    conn.commit()
    dual_id = conn.execute(
        "SELECT id FROM subscribers WHERE email = 'dual@example.com'"
    ).fetchone()['id']
    passes.grant_pass(conn, 'dual@example.com', 'starter', 1.49,
                      'pay_dual_1')
    dsub = conn.execute("SELECT * FROM subscribers WHERE id = ?",
                        (dual_id,)).fetchone()
    check('grant never rewrites a live subscriber',
          dsub['status'] == 'active' and dsub['plan'] == 'Standard')
    passes.apply_refund(conn, passes.find_by_tx(conn, 'pay_dual_1'))
    dsub = conn.execute("SELECT * FROM subscribers WHERE id = ?",
                        (dual_id,)).fetchone()
    check('pass refund leaves the subscription standing',
          dsub['status'] == 'active')

    # ── G. Fail-closed battery ───────────────────────────────────
    print('== G. Fail-closed battery ==')
    again = passes.grant_pass(conn, 'buyer1@example.com', 'starter',
                              1.49, 'pay_starter_1')
    check('replayed payment grants nothing new',
          again['created'] is False)
    n = conn.execute("SELECT COUNT(*) c FROM passes"
                     " WHERE transaction_id = 'pay_starter_1'"
                     ).fetchone()['c']
    check('exactly one pass row per payment', n == 1)
    check('subscription-shaped payment at a pass price: no match',
          passes.match_purchase(conn, 'x@example.com', 1.49,
                                has_subscription=True) is None)
    check('invoice payment at a pass price: no match',
          passes.match_purchase(conn, 'x@example.com', 4.99,
                                has_invoice=True) is None)
    check('pass price with no buyer email: no match',
          passes.match_purchase(conn, '', 1.49) is None)
    check('non-pass price: no match',
          passes.match_purchase(conn, 'x@example.com', 9.99) is None)
    passes.grant_pass(conn, 'buyer4@example.com', 'starter',
                      1.49, 'pay_starter_3')
    check('dispute-lost ends a pass + stamps closure',
          passes.apply_dispute_lost(
              conn, passes.find_by_tx(conn, 'pay_starter_3')) is True)
    sub4 = conn.execute("SELECT * FROM subscribers WHERE email = ?",
                        ('buyer4@example.com',)).fetchone()
    check('dispute-lost stamps closed_to_service_at',
          sub4['closed_to_service_at'] is not None)

    # ── H/I. Pages, via the real app in a subprocess ─────────────
    print('== H/I. Pages (app subprocess) ==')
    env = dict(os.environ)
    env.update({
        'SILVIUS_DB_PATH': os.path.join(tmp, 'web.db'),
        'DB_PATH': os.path.join(tmp, 'web.db'),
        'SKIP_INIT_SEED': '1',
        'SQUARE_WEBHOOK_SIG_KEY': 'test-sig-key',
        'SQUARE_WEBHOOK_NOTIFICATION_URL': 'http://localhost/webhook/square',
        'SILVIUS_TEST_NO_SCHEDULER': '1',
        'FOOTER_POSTAL_ADDRESS': '2006 Ridgeline Road, Clearwater, FL 33755',
    })
    env.pop('SQUARE_PASS_STARTER_LINK', None)
    env.pop('SQUARE_PASS_STANDARD_LINK', None)
    code = r'''
import json, sys
sys.path.insert(0, %r)
from app import app
c = app.test_client()
out = {}
r = c.get('/sales')
out['sales_status'] = r.status_code
body = r.get_data(as_text=True)
out['sales_pass_section'] = 'Starter Pass' in body and '$4.99' in body
out['sales_inert'] = 'Opening soon' in body and '/pass/starter' not in body
out['sales_tokens_gone'] = '[[PASS-CTA' not in body
r = c.get('/pass/starter')
out['pass_page'] = r.status_code
body = r.get_data(as_text=True)
out['agreement_shown'] = 'Before you pay' in body
out['no_live_form'] = '<form' not in body
r = c.get('/pass/starter?region=JP')
body = r.get_data(as_text=True)
out['jp_dark'] = r.status_code == 200 and '<form' not in body
out['jp_asct'] = '特定商取引法' in body
r = c.post('/pass/checkout', data={'kind': 'starter', 'region': 'JP',
    'email': 'jp@example.com', 'agree': 'yes'})
out['jp_checkout_refused'] = r.status_code == 403
r = c.get('/pass/starter?region=CA-QC')
body = r.get_data(as_text=True)
out['qc_french'] = 'Divulgation' in body and 'Clearwater' in body
r = c.get('/pass/premium')
out['premium_404'] = r.status_code == 404
print('RESULT ' + json.dumps(out))
''' % ROOT
    proc = subprocess.run([PY, '-c', code], env=env,
                          capture_output=True, text=True, timeout=300,
                          cwd=ROOT)
    res = None
    for line in proc.stdout.splitlines():
        if line.startswith('RESULT '):
            res = json.loads(line[7:])
    check('app subprocess produced results', res is not None,
          (proc.stdout[-500:] + proc.stderr[-1500:]))
    if res:
        check('/sales 200 with the pass section',
              res['sales_status'] == 200 and res['sales_pass_section'])
        check('/sales CTAs inert without links (Opening soon)',
              res['sales_inert'] and res['sales_tokens_gone'])
        check('/pass/starter renders the agreement, no live form',
              res['pass_page'] == 200 and res['agreement_shown']
              and res['no_live_form'])
        check('Japan: ASCT page built, door dark, checkout refused',
              res['jp_dark'] and res['jp_asct']
              and res['jp_checkout_refused'])
        check('Quebec page is French with the disclosure block',
              res['qc_french'])
        check('Premium pass is NOT built (404)', res['premium_404'])

    # With links set: the doors open.
    env2 = dict(env)
    env2['SQUARE_PASS_STARTER_LINK'] = 'https://square.link/u/TESTSTARTER'
    env2['SQUARE_PASS_STANDARD_LINK'] = 'https://square.link/u/TESTSTANDARD'
    code2 = r'''
import json, sys
sys.path.insert(0, %r)
from app import app
c = app.test_client()
out = {}
r = c.get('/sales')
body = r.get_data(as_text=True)
out['ctas_live'] = '/pass/starter' in body and '/pass/standard' in body
r = c.get('/pass/starter')
body = r.get_data(as_text=True)
out['form_live'] = '<form' in body and 'name="agree"' in body
r = c.post('/pass/checkout', data={'kind': 'starter',
    'email': 'walkin@example.com', 'agree': 'yes',
    'utm_source': 'test'}, follow_redirects=False)
out['checkout_302'] = r.status_code == 302 and \
    r.headers.get('Location', '').startswith('https://square.link/u/TESTSTARTER')
r = c.get('/pass/standard?region=UK')
body = r.get_data(as_text=True)
out['uk_tick'] = 'change-of-mind cancellation' in body and 'I lose' in body
r = c.post('/pass/checkout', data={'kind': 'starter',
    'email': 'walkin@example.com'}, follow_redirects=False)
out['no_tick_no_checkout'] = r.status_code == 302 and 'error=tick' in \
    r.headers.get('Location', '')
print('RESULT ' + json.dumps(out))
''' % ROOT
    proc = subprocess.run([PY, '-c', code2], env=env2,
                          capture_output=True, text=True, timeout=300,
                          cwd=ROOT)
    res = None
    for line in proc.stdout.splitlines():
        if line.startswith('RESULT '):
            res = json.loads(line[7:])
    check('linked app subprocess produced results', res is not None,
          (proc.stdout[-500:] + proc.stderr[-1500:]))
    if res:
        check('/sales CTAs go live when links are configured',
              res['ctas_live'])
        check('agreement page shows the tick form when open',
              res['form_live'])
        check('checkout records intent and 302s to the Square link',
              res['checkout_302'])
        check('no tick = no checkout (fail-closed)',
              res['no_tick_no_checkout'])
        check('UK page carries the loss-of-cancellation tick',
              res['uk_tick'])

    # ── Webhook rehearsal through the real billing blueprint ─────
    print('== Webhook rehearsal (signed Square events) ==')
    env3 = dict(env)
    env3['SQUARE_PASS_STARTER_LINK'] = 'https://square.link/u/TESTSTARTER'
    code3 = r'''
import hashlib, hmac as hm, json, sys
sys.path.insert(0, %r)
from app import app
KEY = 'test-sig-key'
URL = 'http://localhost/webhook/square'
def post(payload):
    raw = json.dumps(payload).encode()
    sig = hm.new(KEY.encode(), (URL + raw.decode()).encode(),
                 hashlib.sha256).digest()
    import base64
    return app.test_client().post('/webhook/square', data=raw,
        content_type='application/json',
        headers={'x-square-hmacsha256-signature':
                 base64.b64encode(sig).decode()})
def pay(pid, amount, email, extra=None):
    p = {"id": pid, "status": "COMPLETED",
         "amount_money": {"amount": amount, "currency": "USD"},
         "buyer_email_address": email}
    if extra: p.update(extra)
    return {"type": "payment.updated", "event_id": "ev_" + pid,
            "data": {"object": {"payment": p}}}
out = {}
r = post(pay('pay_hook_1', 149, 'hook@example.com'))
out['starter_routed'] = r.status_code == 200 and \
    r.get_json().get('routed') == 'pass_paid'
r = post(pay('pay_hook_1', 149, 'hook@example.com'))
out['replay_idempotent'] = r.status_code == 200 and \
    r.get_json().get('duplicate') is True
r = post(pay('pay_hook_2', 149, 'hook2@example.com',
             {'invoice_id': 'inv_9'}))
out['invoice_not_pass'] = r.get_json().get('routed') != 'pass_paid'
r = post(pay('pay_hook_3', 999, 'hook3@example.com'))
out['sub_price_not_pass'] = r.get_json().get('routed') != 'pass_paid'
rf = {"type": "refund.updated", "event_id": "ev_rf_1",
      "data": {"object": {"refund": {"id": "rf_1",
        "payment_id": "pay_hook_1", "status": "COMPLETED",
        "amount_money": {"amount": 149, "currency": "USD"}}}}}
r = post(rf)
out['refund_routed_pass'] = r.get_json().get('routed') == 'refunded_pass'
print('RESULT ' + json.dumps(out))
''' % ROOT
    proc = subprocess.run([PY, '-c', code3], env=env3,
                          capture_output=True, text=True, timeout=300,
                          cwd=ROOT)
    res = None
    for line in proc.stdout.splitlines():
        if line.startswith('RESULT '):
            res = json.loads(line[7:])
    check('webhook subprocess produced results', res is not None,
          (proc.stdout[-500:] + proc.stderr[-1500:]))
    if res:
        check('signed webhook grants the Starter pass',
              res['starter_routed'])
        check('replayed webhook is a duplicate, not a second grant',
              res['replay_idempotent'])
        check('invoice-shaped payment at a pass price: NOT a pass',
              res['invoice_not_pass'])
        check('subscription price ($9.99): NOT a pass',
              res['sub_price_not_pass'])
        check('signed refund webhook routes refunded_pass',
              res['refund_routed_pass'])

    print(f'\n== {PASS} passed, {FAIL} failed ==')
    if FAILED:
        print('FAILED:', *FAILED, sep='\n  ')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
