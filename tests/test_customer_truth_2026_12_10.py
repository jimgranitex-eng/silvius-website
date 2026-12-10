"""Fix-It-All Desk D — Customer Truth (2026-12-10).

D1  T360-2: simple-shape book converges to canonical; rows preserved;
    rich inserts + record_subscriber_issue work on the converged book.
D2  T360-2: rich-shape book converges; simple-shape celery insert
    shape no longer needed — record works either way.
D3  T360-1: archive_delivery writes final HTML to user_vault, stamps
    delivery_logs.article_id, idempotent per delivery; reverse lookup
    resolves the cited piece.
D4  T360-5: delivered/opened recorded; bounce + complaint write
    suppression intents and unsubscribe the subscriber.
D5  CC-2: stamp line injects under hero + footer, idempotent;
    template renders stamp_line in both slots.
D6  CC-4: gate_for_send with reservoir_id links the asset to its
    content row; a later send backfills a NULL reservoir_id.
D7  G-N3: guard_intake_text redacts a card number and records the
    discard with zero digits; support_bot.add_message never stores
    the number.
D8  G-10/G-8: FAQ copy — no instant bot refund; refund answer names
    the #SIL-REF Owner's Queue; cadence is per-tier.
D9  Retention: dedicated complaint flag drives silent-stayer
    exclusion; snapshot job freezes a row.
D10 Grading re-render: 1-photo stock is brought to the photo rule;
    used rows untouched; idempotent.
D11 Reconcile wiring: scheduler source carries the reconcile +
    snapshot jobs; job spec file exists.
"""
import json
import os
import sqlite3
import sys
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, 'tools'))

import customer_truth as ct

TEST_PAN = '4242 4242 4242 4242'


def _subs(conn):
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT UNIQUE, plan TEXT, status TEXT, join_date TEXT,"
        " cancelled_at TEXT, last_engaged TEXT)")
    conn.commit()


class TestSchemaRace(unittest.TestCase):
    def test_simple_book_converges(self):
        conn = sqlite3.connect(':memory:')
        _subs(conn)
        conn.execute("INSERT INTO subscribers (email, plan, status)"
                     " VALUES ('a@x.com', 'Standard', 'active')")
        conn.execute(
            "CREATE TABLE subscriber_issues (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, email TEXT, article_id INTEGER, sent_at TEXT,"
            " created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("INSERT INTO subscriber_issues (email, article_id,"
                     " sent_at) VALUES ('a@x.com', 7, '2026-12-01 00:00:00')")
        conn.commit()
        ct.ensure_subscriber_issues(conn)
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(subscriber_issues)")}
        self.assertTrue({'subscriber_id', 'issue_number', 'subject',
                         'content', 'status', 'grade'} <= cols)
        row = conn.execute("SELECT email, article_id, subscriber_id"
                           " FROM subscriber_issues").fetchone()
        self.assertEqual(row, ('a@x.com', 7, 1))  # preserved + backfilled
        rid = ct.record_subscriber_issue(conn, 'a@x.com', article_id=8,
                                         subject='S', content='body')
        self.assertIsNotNone(rid)
        r2 = conn.execute("SELECT issue_number, status FROM"
                          " subscriber_issues WHERE id = ?", (rid,)).fetchone()
        self.assertEqual(r2, (1, 'sent'))
        ct.ensure_subscriber_issues(conn)  # idempotent

    def test_rich_book_converges(self):
        conn = sqlite3.connect(':memory:')
        _subs(conn)
        conn.execute("INSERT INTO subscribers (email, plan, status)"
                     " VALUES ('b@x.com', 'Standard', 'active')")
        conn.execute(
            "CREATE TABLE subscriber_issues (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, subscriber_id INTEGER NOT NULL,"
            " issue_number INTEGER NOT NULL, subject TEXT, content TEXT,"
            " sent_at TEXT, status TEXT DEFAULT 'sent', grade TEXT)")
        conn.execute("INSERT INTO subscriber_issues (subscriber_id,"
                     " issue_number, subject) VALUES (1, 3, 'old')")
        conn.commit()
        ct.ensure_subscriber_issues(conn)
        rid = ct.record_subscriber_issue(conn, 'b@x.com', article_id=9)
        self.assertIsNotNone(rid)
        self.assertEqual(conn.execute(
            "SELECT email FROM subscriber_issues WHERE id = ?",
            (rid,)).fetchone()[0], 'b@x.com')


class TestArchive(unittest.TestCase):
    def test_archive_and_resolve(self):
        conn = sqlite3.connect(':memory:')
        conn.execute("CREATE TABLE delivery_logs (id INTEGER PRIMARY KEY"
                     " AUTOINCREMENT, target_email TEXT, subject TEXT,"
                     " status TEXT, article_id INTEGER)")
        conn.execute("INSERT INTO delivery_logs (target_email, subject,"
                     " status) VALUES ('a@x.com', 'S', 'sent')")
        conn.commit()
        html = '<html><body><p>THE EXACT PRINTED PIECE</p></body></html>'
        vid = ct.archive_delivery(conn, 'a@x.com', html, article_id=42,
                                  asset_id='SLV-A-000001', delivery_log_id=1)
        self.assertIsNotNone(vid)
        self.assertEqual(conn.execute("SELECT article_id FROM delivery_logs"
                                      " WHERE id = 1").fetchone()[0], 42)
        vid2 = ct.archive_delivery(conn, 'a@x.com', html, article_id=42,
                                   delivery_log_id=1)
        self.assertEqual(vid, vid2)  # idempotent
        got = ct.resolve_cited_piece(conn, email='a@x.com', article_id=42)
        self.assertIn('THE EXACT PRINTED PIECE', got['html'])


class TestWebhookEvents(unittest.TestCase):
    def test_events_and_suppression_intent(self):
        conn = sqlite3.connect(':memory:')
        _subs(conn)
        conn.execute("INSERT INTO subscribers (email, plan, status)"
                     " VALUES ('a@x.com', 'Standard', 'active')")
        conn.commit()
        r = ct.handle_resend_event(conn, {'type': 'email.delivered',
            'data': {'to': ['a@x.com'], 'email_id': 'msg-1'}})
        self.assertTrue(r['recorded'])
        r = ct.handle_resend_event(conn, {'type': 'email.bounced',
            'data': {'to': ['a@x.com'], 'email_id': 'msg-1'}})
        self.assertTrue(r['suppression_intent'])
        self.assertEqual(conn.execute("SELECT reason FROM suppression_intents"
                                      ).fetchone()[0], 'bounce')
        self.assertEqual(conn.execute("SELECT status FROM subscribers"
                                      ).fetchone()[0], 'unsubscribed')
        r = ct.handle_resend_event(conn, {'type': 'email.complained',
            'data': {'to': ['a@x.com'], 'email_id': 'msg-2'}})
        self.assertTrue(r['suppression_intent'])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM delivery_events"
                                      ).fetchone()[0], 3)
        r = ct.handle_resend_event(conn, {'type': 'email.sent',
            'data': {'to': ['a@x.com']}})
        self.assertTrue(r['recorded'])


class TestStampLine(unittest.TestCase):
    def test_inject_and_template(self):
        html = '<html><body><img src="hero.jpg"><p>body</p></body></html>'
        out = ct.inject_stamp_line(html, 'Issue SLV-ISSUE-0007 · Asset SLV-A-000001')
        self.assertEqual(out.count('SLV-ISSUE-0007'), 2)  # hero + footer
        self.assertEqual(ct.inject_stamp_line(out, 'Issue SLV-ISSUE-0007 · Asset SLV-A-000001'), out)
        from jinja2 import Template
        tpl = Template(open(os.path.join(
            REPO_ROOT, 'templates', 'newsletter_premium.html')).read())
        rendered = tpl.render(main_content='<p>x</p>',
                              stamp_line='Issue SLV-ISSUE-0007',
                              issue_date='', issue_number=None, token=None)
        self.assertEqual(rendered.count('SLV-ISSUE-0007'), 2)


class TestRegistryLinkage(unittest.TestCase):
    def test_gate_links_reservoir(self):
        import asset_registry as ar
        conn = sqlite3.connect(':memory:')
        html = ('<html><body><p>' + ('word ' * 60) +
                '</p></body></html>')
        ok, reason, aid = ar.gate_for_send(conn, 'Subj', html, reservoir_id=123)
        self.assertTrue(ok, reason)
        self.assertEqual(ar.get_asset(conn, aid)['reservoir_id'], 123)

    def test_gate_backfills_null(self):
        import asset_registry as ar
        conn = sqlite3.connect(':memory:')
        html = '<html><body><p>' + ('other ' * 60) + '</p></body></html>'
        ok, _, aid = ar.gate_for_send(conn, 'Subj2', html)
        self.assertTrue(ok)
        self.assertIsNone(ar.get_asset(conn, aid)['reservoir_id'])
        ok, _, aid2 = ar.gate_for_send(conn, 'Subj2', html, reservoir_id=77)
        self.assertTrue(ok)
        self.assertEqual(aid, aid2)
        self.assertEqual(ar.get_asset(conn, aid)['reservoir_id'], 77)


class TestCardGuardIntake(unittest.TestCase):
    def test_guard_redacts_and_records_no_digits(self):
        conn = sqlite3.connect(':memory:')
        _subs(conn)
        conn.execute("INSERT INTO subscribers (email, plan, status)"
                     " VALUES ('a@x.com', 'Standard', 'active')")
        conn.commit()
        import customer_crm as crm
        crm.ensure_tables(conn)
        found, redacted = ct.guard_intake_text(
            conn, 'a@x.com', f'my card is {TEST_PAN} thanks', source='email')
        self.assertEqual(found, 1)
        self.assertNotIn('4242', redacted)
        ev = conn.execute("SELECT note FROM customer_events WHERE"
                          " event_type = 'card_data_discarded'").fetchone()
        self.assertIsNotNone(ev)
        self.assertNotIn('4242', ev[0])

    def test_support_bot_message_never_stores_pan(self):
        # support_bot writes through db.py's book; point it at a temp DB.
        import tempfile
        fd, path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        _prev = os.environ.get('SILVIUS_DB_PATH')
        os.environ['SILVIUS_DB_PATH'] = path
        try:
            import importlib
            import db as dbmod
            importlib.reload(dbmod)
            import support_bot
            importlib.reload(support_bot)
            support_bot.ensure_support_schema()
            tid = support_bot.create_ticket(
                'a@x.com', 'help', 'general', None, 'neutral', False, '', None, False)
            support_bot.add_message(tid, 'user', f'card {TEST_PAN}')
            conn = sqlite3.connect(path)
            stored = conn.execute("SELECT content FROM support_messages"
                                  " WHERE ticket_id = ?", (tid,)).fetchall()
            self.assertTrue(stored)
            for (c,) in stored:
                self.assertNotIn('4242', c)
            conn.close()
        finally:
            # Restore the process state this test borrowed, so
            # neighbour suites in the same run are unaffected.
            if _prev is None:
                os.environ.pop('SILVIUS_DB_PATH', None)
            else:
                os.environ['SILVIUS_DB_PATH'] = _prev
            try:
                import importlib as _il
                import db as _dbm
                _il.reload(_dbm)
                import support_bot as _sb
                _il.reload(_sb)
            except Exception:
                pass
            os.unlink(path)


class TestFaqCopy(unittest.TestCase):
    def test_faq_answers(self):
        import support_bot
        by_tag = {f['tag']: f['responses'][0] for f in support_bot.SUPPORT_FAQS}
        refund = by_tag['refund']
        self.assertNotIn('will issue instantly', refund)
        self.assertNotIn('bot will issue', refund)
        self.assertIn('#SIL-REF', refund)
        self.assertIn('decided personally by the owner', refund)
        self.assertNotIn('will issue instantly', refund)
        cadence = by_tag['schedule_frequency'] + by_tag['newsletter_not_received']
        self.assertIn('Starter arrives weekly', cadence)
        self.assertIn('Standard and Premium arrive daily', cadence)
        src = open(os.path.join(REPO_ROOT, 'app.py')).read()
        self.assertNotIn('our bot will issue instantly', src)


class TestRetentionFlagSnapshot(unittest.TestCase):
    def _book(self):
        conn = sqlite3.connect(':memory:')
        _subs(conn)
        conn.execute("CREATE TABLE support_tickets (id INTEGER PRIMARY KEY"
                     " AUTOINCREMENT, email TEXT, category TEXT,"
                     " escalated INTEGER DEFAULT 0)")
        conn.execute("INSERT INTO subscribers (email, plan, status, join_date)"
                     " VALUES ('sally@x.com', 'Standard', 'active',"
                     " '2026-01-01T00:00:00Z')")
        conn.execute("INSERT INTO subscribers (email, plan, status, join_date)"
                     " VALUES ('angry@x.com', 'Standard', 'active',"
                     " '2026-01-01T00:00:00Z')")
        conn.commit()
        return conn

    def test_flag_drives_silent_stayers(self):
        conn = self._book()
        import retention_stats as rs
        tid = conn.execute("INSERT INTO support_tickets (email, category)"
                           " VALUES ('angry@x.com', 'general')").lastrowid
        conn.commit()
        # proxy alone would NOT exclude angry (general, not escalated)
        self.assertEqual(rs.silent_stayers(conn)['count'], 2)
        ct.flag_ticket_complaint(conn, tid)
        out = rs.silent_stayers(conn)
        self.assertEqual(out['count'], 1)
        self.assertEqual(out['subscriber_ids'], [1])

    def test_snapshot(self):
        conn = self._book()
        snap = ct.take_retention_snapshot(conn, at='2026-12-10T00:00:00Z')
        self.assertIn('line', snap)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM"
                                      " retention_snapshots").fetchone()[0], 1)


class TestRerender(unittest.TestCase):
    def test_stock_brought_to_rule(self):
        conn = sqlite3.connect(':memory:')
        conn.execute("CREATE TABLE content_reservoir (id INTEGER PRIMARY KEY"
                     " AUTOINCREMENT, niche_topic TEXT, finished_newsletter"
                     " TEXT, is_used INTEGER DEFAULT 0)")
        body = ('<p>' + ('word ' * 300) + '</p>')  # long: target 3
        one = f'<img src="hero-a.jpg">{body}'
        used = f'<img src="hero-a.jpg">{body}'
        conn.execute("INSERT INTO content_reservoir (niche_topic,"
                     " finished_newsletter, is_used) VALUES ('Tech', ?, 0)", (one,))
        conn.execute("INSERT INTO content_reservoir (niche_topic,"
                     " finished_newsletter, is_used) VALUES ('Tech', ?, 1)", (used,))
        conn.commit()
        pool = ['p1.jpg', 'p2.jpg', 'p3.jpg']
        out = ct.rerender_reservoir_stock(conn, image_pool=pool)
        self.assertEqual(out['updated'], 1)
        new = conn.execute("SELECT finished_newsletter FROM content_reservoir"
                           " WHERE id = 1").fetchone()[0]
        self.assertEqual(new.count('<img'), 3)
        self.assertEqual(conn.execute("SELECT finished_newsletter FROM"
                                      " content_reservoir WHERE id = 2"
                                      ).fetchone()[0], used)
        out2 = ct.rerender_reservoir_stock(conn, image_pool=pool)
        self.assertEqual(out2['updated'], 0)  # idempotent


class TestWiring(unittest.TestCase):
    def test_scheduler_and_specs(self):
        src = open(os.path.join(REPO_ROOT, 'app.py')).read()
        self.assertIn("_scheduled_delivery_reconcile", src)
        self.assertIn("id='delivery_reconcile'", src)
        self.assertIn("id='retention_snapshot'", src)
        spec = json.load(open(os.path.join(
            REPO_ROOT, 'ops', 'jobs', 'desk-d-jobs.json')))
        self.assertEqual(len(spec['jobs']), 3)
        wh = src[src.index("def api_webhooks_resend"):]
        self.assertIn('handle_resend_event', wh[:3000])


if __name__ == '__main__':
    unittest.main()
