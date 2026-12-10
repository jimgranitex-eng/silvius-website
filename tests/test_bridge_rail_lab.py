#!/usr/bin/env python3
"""
LAB verification for the staged bridge rail (blueprints/bridge_rail.py).

Runs the REAL blueprint code against a throwaway SQLite book with a fake
`stripe` module injected (deterministic legs), proving:
  A. Flag OFF  -> checkout + webhook fail closed (503 bridge_rail_dark);
     the pre-existing billing paths answer exactly as before.
  B. Flag ON (test config) -> a Checkout session is created with the right
     shape (subscription mode, 3-day trial, no-card collection, tier price);
     signed webhooks book into the SAME ledger the Square Bridge writes
     (paid / failed->past_due / subscription-cancelled / idempotent);
     a bad signature is rejected; the admin bridge cancel is key-gated and
     cancels the Stripe subscription when the rail is live.

Run:  /tmp/bridge-venv/bin/python tests/test_bridge_rail_lab.py
Exit code 0 = all legs passed.
"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from types import SimpleNamespace

# --- throwaway book, set BEFORE db import (db reads env at import time) ---
_tmp = tempfile.mkdtemp(prefix="bridge-lab-")
os.environ["SILVIUS_DB_PATH"] = os.path.join(_tmp, "lab.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# --- fake stripe module (records calls; real Stripe signature scheme) ---
RECORDED = {"session_create": [], "subscription_cancel": []}


class _FakeSession:
    @staticmethod
    def create(**kwargs):
        RECORDED["session_create"].append(kwargs)
        return SimpleNamespace(id="cs_test_123", url="https://checkout.stripe.com/c/pay/cs_test_123")


class _FakeSubscription:
    @staticmethod
    def cancel(sub_id):
        RECORDED["subscription_cancel"].append(sub_id)
        return SimpleNamespace(id=sub_id, status="canceled")


class _FakeWebhook:
    @staticmethod
    def construct_event(payload, sig_header, secret):
        parts = dict(p.split("=", 1) for p in sig_header.split(",") if "=" in p)
        signed = f"{parts['t']}.".encode() + payload
        expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, parts.get("v1", "")):
            raise Exception("signature mismatch")
        return json.loads(payload.decode())


fake_stripe = SimpleNamespace(
    checkout=SimpleNamespace(Session=_FakeSession),
    Subscription=_FakeSubscription,
    Webhook=_FakeWebhook,
    api_key=None,
)
sys.modules["stripe"] = fake_stripe

from flask import Flask  # noqa: E402
import db  # noqa: E402
from blueprints.billing import billing_bp  # noqa: E402
from blueprints.bridge_rail import bridge_bp  # noqa: E402

db.init_schema()
# Mirror app.py's boot migrations (ensure_basic_tables): the deployed book
# carries revenue_ledger.status/customer_email/source and the subscribers
# entitlement columns; db.init_schema alone creates the thin versions.
for _alter in (
    "ALTER TABLE revenue_ledger ADD COLUMN status TEXT",
    "ALTER TABLE revenue_ledger ADD COLUMN customer_email TEXT",
    "ALTER TABLE subscribers ADD COLUMN square_customer_id TEXT",
    "ALTER TABLE subscribers ADD COLUMN square_subscription_id TEXT",
    "ALTER TABLE subscribers ADD COLUMN period_ends_at TEXT",
    "ALTER TABLE subscribers ADD COLUMN past_due_since TEXT",
    "ALTER TABLE subscribers ADD COLUMN cancelled_at TEXT",
    "ALTER TABLE subscribers ADD COLUMN cancel_reason TEXT",
):
    try:
        db.execute_sql(_alter, commit=True)
    except Exception:
        pass
app = Flask(__name__)
app.register_blueprint(billing_bp)
app.register_blueprint(bridge_bp)
client = app.test_client()

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name} {extra if not cond else ''}")


def sign(payload_bytes, secret):
    t = str(int(time.time()))
    sig = hmac.new(secret.encode(), f"{t}.".encode() + payload_bytes, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


def post_event(event, secret="whsec_test_fake"):
    raw = json.dumps(event).encode()
    return client.post("/webhook/stripe-bridge", data=raw,
                       headers={"Stripe-Signature": sign(raw, secret),
                                "Content-Type": "application/json"})


print("== Phase A: rail DARK (default) ==")
for k in ("BRIDGE_RAIL", "STRIPE_SECRET_KEY", "STRIPE_PRICE_STARTER",
          "STRIPE_PRICE_STANDARD", "STRIPE_PRICE_PREMIUM", "STRIPE_BRIDGE_WEBHOOK_SECRET"):
    os.environ.pop(k, None)
r = client.get("/api/bridge/health")
check("health reports enabled=False", r.status_code == 200 and r.get_json()["enabled"] is False)
r = client.post("/api/bridge/create-checkout-session", json={"plan": "starter", "email": "a@b.c"})
check("dark checkout -> 503 bridge_rail_dark", r.status_code == 503 and r.get_json()["error"] == "bridge_rail_dark")
r = client.post("/webhook/stripe-bridge", data=b"{}")
check("dark webhook -> 503 bridge_rail_dark", r.status_code == 503 and r.get_json()["error"] == "bridge_rail_dark")
r = client.post("/webhook/stripe", data=b"{}")
check("existing /webhook/stripe stub unchanged (503)", r.status_code == 503)
r = client.post("/webhook/square", data=b"{}")
check("existing /webhook/square unchanged (503, no sig key)", r.status_code == 503)

print("== Phase B: rail ON, test config, fake Stripe ==")
os.environ.update({
    "BRIDGE_RAIL": "on",
    "STRIPE_SECRET_KEY": "sk_test_fake_lab",
    "STRIPE_PRICE_STARTER": "price_starter_lab",
    "STRIPE_PRICE_STANDARD": "price_standard_lab",
    "STRIPE_PRICE_PREMIUM": "price_premium_lab",
    "STRIPE_BRIDGE_WEBHOOK_SECRET": "whsec_test_fake",
    "ADMIN_API_KEY": "lab-admin-key",
})
db.execute_sql("INSERT INTO subscribers (email, plan, status, join_date) VALUES ('robert@example.com', 'trial', 'trial', datetime('now'))", commit=True)
db.execute_sql("INSERT INTO subscribers (email, plan, status, join_date) VALUES ('second@example.com', 'Standard', 'active', datetime('now'))", commit=True)

r = client.get("/api/bridge/health")
check("health enabled=True mode=test", r.get_json()["enabled"] is True and r.get_json()["mode"] == "test")

r = client.post("/api/bridge/create-checkout-session", json={"plan": "standard", "email": "robert@example.com"})
body = r.get_json()
check("checkout -> 200 + hosted url", r.status_code == 200 and body.get("url", "").startswith("https://checkout.stripe.com/"))
kw = RECORDED["session_create"][-1]
check("session is subscription mode", kw["mode"] == "subscription")
check("session price = Standard price id", kw["line_items"][0]["price"] == "price_standard_lab")
check("3-day trial set", kw["subscription_data"]["trial_period_days"] == 3)
check("no-card trial (payment_method_collection=if_required)", kw["payment_method_collection"] == "if_required")
check("customer_email carried (name/email only posture)", kw["customer_email"] == "robert@example.com")

inv_paid = {"type": "invoice.paid", "data": {"object": {
    "id": "in_lab_1", "customer": "cus_lab_1", "subscription": "sub_lab_1",
    "customer_email": "robert@example.com", "amount_paid": 999}}}
r = post_event(inv_paid)
check("invoice.paid -> 200 routed paid", r.status_code == 200 and r.get_json().get("routed") == "paid")
row = db.fetch_one("SELECT * FROM revenue_ledger WHERE transaction_id = 'in_lab_1'")
check("ledger row source=stripe status=paid amount=9.99",
      row and row["source"] == "stripe" and row["status"] == "paid" and abs(row["amount"] - 9.99) < 0.001)
sub = db.fetch_one("SELECT * FROM subscribers WHERE email = 'robert@example.com'")
check("subscriber promoted to Standard/active", sub["plan"] == "Standard" and sub["status"] == "active")
check("stripe ids linked", sub.get("stripe_customer_id") == "cus_lab_1" and sub.get("stripe_subscription_id") == "sub_lab_1")

r = post_event(inv_paid)
n = db.scalar("SELECT COUNT(1) FROM revenue_ledger WHERE transaction_id = 'in_lab_1' AND status = 'paid'")
check("duplicate invoice.paid is idempotent (1 row)", int(n) == 1)

inv_fail = {"type": "invoice.payment_failed", "data": {"object": {
    "id": "in_lab_2", "customer": "cus_lab_1", "subscription": "sub_lab_1",
    "customer_email": "robert@example.com", "amount_due": 999}}}
r = post_event(inv_fail)
sub = db.fetch_one("SELECT * FROM subscribers WHERE email = 'robert@example.com'")
check("invoice.payment_failed -> past_due (never 'paid')",
      r.status_code == 200 and sub["status"] == "past_due" and sub["past_due_since"])

sub_del = {"type": "customer.subscription.deleted", "data": {"object": {
    "id": "sub_lab_1", "customer": "cus_lab_1", "status": "canceled"}}}
r = post_event(sub_del)
sub = db.fetch_one("SELECT * FROM subscribers WHERE email = 'robert@example.com'")
canc = db.fetch_one("SELECT * FROM subscriber_cancellations WHERE email = 'robert@example.com'")
check("subscription.deleted -> internal cancel + audit row",
      sub["status"] == "cancelled" and canc and canc["source"] == "stripe-bridge-webhook")

raw = json.dumps(inv_paid).encode()
r = client.post("/webhook/stripe-bridge", data=raw,
                headers={"Stripe-Signature": "t=1,v1=deadbeef", "Content-Type": "application/json"})
check("bad signature -> 400 rejected", r.status_code == 400)

r = client.post("/api/admin/bridge/cancel", json={"email": "second@example.com"})
check("admin bridge cancel without key -> 401", r.status_code == 401)
db.execute_sql("UPDATE subscribers SET stripe_subscription_id = 'sub_lab_2' WHERE email = 'second@example.com'", commit=True)
r = client.post("/api/admin/bridge/cancel", json={"email": "second@example.com", "reason": "lab_test"},
                headers={"X-Admin-Key": "lab-admin-key"})
sub2 = db.fetch_one("SELECT * FROM subscribers WHERE email = 'second@example.com'")
check("admin bridge cancel -> stripe cancel called + internal cancel",
      r.status_code == 200 and RECORDED["subscription_cancel"] == ["sub_lab_2"] and sub2["status"] == "cancelled")

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
print("ALL LAB LEGS PASSED")
