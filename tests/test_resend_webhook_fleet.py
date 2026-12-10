"""Support Fleet port — Resend Inbound webhook (email.received).

Proves the behaviour of record (EMAIL-FLEET-STANDUP-2026-12-08.md)
in this tree: a validly Svix-signed email.received payload opens a
ticket in the sector queue its To: address names, with that queue's
#SIL-### number; a refund ask anywhere draws a #SIL-REF-* number
into the Owner's Refund Queue; forged or unsigned payloads die at
the signature gate (403) and create nothing.
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TEST_KEY = base64.b64encode(b'fleet-test-secret-key-32-bytes!!').decode()
os.environ['RESEND_WEBHOOK_SECRET'] = 'whsec_' + _TEST_KEY


def _sign(raw: bytes, msg_id: str = 'msg_test_1', ts: str = None) -> dict:
    ts = ts or str(int(time.time()))
    signed = f"{msg_id}.{ts}.".encode() + raw
    sig = base64.b64encode(
        hmac.new(base64.b64decode(_TEST_KEY), signed, hashlib.sha256).digest()
    ).decode()
    return {
        'svix-id': msg_id,
        'svix-timestamp': ts,
        'svix-signature': f'v1,{sig}',
        'Content-Type': 'application/json',
    }


def _payload(to, subject='Help please', text='I need help with my account.',
             frm='reader@example.com', etype='email.received'):
    return json.dumps({
        'type': etype,
        'data': {
            'email_id': 'em_test_123',
            'from': frm,
            'to': [to],
            'subject': subject,
            'text': text,
        },
    }).encode()


class ResendWebhookFleetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        db = os.path.join(cls.temp_dir.name, 'fleet_test.db')
        os.environ['SILVIUS_DB_PATH'] = db
        os.environ['DB_PATH'] = db
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        os.environ['SKIP_INIT_SEED'] = '1'
        import app as app_module
        cls.m = app_module
        cls.client = app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def _ticket_count(self):
        row = self.m.fetch_one("SELECT COUNT(*) AS n FROM support_tickets")
        return int(row['n']) if row else 0

    def test_01_signed_billing_opens_billing_ticket(self):
        raw = _payload('billing@silvius.world',
                       subject='Charged twice',
                       text='I was charged twice this month.')
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                headers=_sign(raw))
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertEqual(body['queue'], 'billing')
        self.assertEqual(body['ticket_ref'], '#SIL-BIL-0001')
        row = self.m.fetch_one(
            "SELECT * FROM support_tickets WHERE id = ?", (body['ticket_id'],))
        self.assertEqual(row['category'], 'billing')
        self.assertEqual(row['queue'], 'billing')
        self.assertEqual(row['ticket_ref'], '#SIL-BIL-0001')
        self.assertEqual(row['source'], 'email')
        self.assertEqual(row['assigned_seat'], 'EN-03')
        msg = self.m.fetch_one(
            "SELECT * FROM support_messages WHERE ticket_id = ?",
            (body['ticket_id'],))
        self.assertIsNotNone(msg)
        self.assertEqual(msg['via'], 'email')
        self.assertIn('charged twice', msg['content'])

    def test_02_signed_refund_ask_draws_ref_number(self):
        raw = _payload('support@silvius.world',
                       subject='Please refund my last charge',
                       text='I want a refund for this month.')
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                headers=_sign(raw, msg_id='msg_test_2'))
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertEqual(body['ticket_ref'], '#SIL-REF-0001')
        self.assertEqual(body['queue'], 'billing')
        row = self.m.fetch_one(
            "SELECT * FROM support_tickets WHERE id = ?", (body['ticket_id'],))
        self.assertEqual(row['escalation'], 'refund')
        self.assertEqual(row['assigned_seat'], 'EN-05')
        self.assertEqual(int(row['escalated']), 1)

    def test_03_signed_signup_and_technical_sectors(self):
        raw = _payload('signup@silvius.world',
                       subject='How do I join?',
                       text='I want to start the trial.')
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                headers=_sign(raw, msg_id='msg_test_3'))
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.assertEqual(resp.get_json()['queue'], 'signup')
        self.assertEqual(resp.get_json()['ticket_ref'], '#SIL-SGN-0001')

        raw = _payload('tech@silvius.world',
                       subject='Cannot open my email',
                       text='The newsletter will not open in my mail app.')
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                headers=_sign(raw, msg_id='msg_test_4'))
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.assertEqual(resp.get_json()['queue'], 'technical')
        self.assertEqual(resp.get_json()['ticket_ref'], '#SIL-TEC-0001')

    def test_04_forged_signature_403_no_ticket(self):
        before = self._ticket_count()
        raw = _payload('billing@silvius.world')
        headers = _sign(raw, msg_id='msg_forged')
        headers['svix-signature'] = 'v1,' + base64.b64encode(
            b'forgedforgedforgedforgedforged12').decode()
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                headers=headers)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self._ticket_count(), before)

    def test_05_unsigned_403_no_ticket(self):
        before = self._ticket_count()
        raw = _payload('billing@silvius.world')
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                content_type='application/json')
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self._ticket_count(), before)

    def test_06_signed_other_event_acknowledged_no_ticket(self):
        # Updated 2026-12-10 (Fix-It-All Desk B, Assurance A-5): receipt
        # events are no longer acknowledged-and-ignored — they are
        # recorded on the delivery_events timeline (the lab's tracer
        # branch, ported). The fleet contract this test guards is
        # unchanged: a delivered event opens NO support ticket.
        # (Merged 2026-12-10: Desk D's T360-5 timeline write runs in
        # the same handler via customer_truth.handle_resend_event.)
        before = self._ticket_count()
        raw = _payload('reader@example.com', etype='email.delivered')
        resp = self.client.post('/api/webhooks/resend', data=raw,
                                headers=_sign(raw, msg_id='msg_test_6'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json().get('recorded'), 'email.delivered')
        self.assertEqual(self._ticket_count(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
