"""Per-issue customer grading (James's order 2026-12-10 01:52 ET).

The feature from his original code, lost in the v3 rewrite: every
letter carries a review of the letter itself — liked-it or not,
stars, a comment — and the grades build the preference profile that
shapes the customer's future issues. Covers:

  IG1  grade tokens round-trip; a tampered token verifies as None.
  IG2  a grade records only against a delivery record (asset
       ledger), stamped with SLV-C + SLV-ISSUE; no delivery = refuse.
  IG3  one grade per customer per issue: re-grading updates the
       same row (new stars land, an unresent comment is kept).
  IG4  a card number pasted into a comment is redacted pre-storage.
  IG5  James's eight tags validate; an unknown tag is refused.
  IG6  the rating block carries token links for stars 1-5 + liked /
       not-for-me; injection honours placement (bottom before
       </body>, top after the hero) and never double-injects.
  IG7  THE WORKED EXAMPLE: a synthetic 90-day grading history
       produces the profile (photo affinity negative, target photo
       count 1, length band 'short', themes counted, a preference
       shift on the timeline, profile readable via customer_history)
       — and the day-93 serve differs because of it (the engine
       render under serve_adjustments carries exactly 1 photo and
       fewer words than the house-default render).
  IG8  blueprint end-to-end: one-tap star on landing, comment+tags
       update the same row, state read, the legacy /api/rate-issue
       surface writes the new system + mirrors the old row, admin
       reads demand the house key.
  IG9  legacy issue_ratings fold in one-way and idempotently.
  IG10 db.py canonical schema carries both grading tables.
  IG11 template audit: the engines now render James's shape — hero
       first, margin wrapper (v11.0.5), 2-3 photos scaled to length.
  IG12 the send choke point injects the block (captured payload):
       a known subscriber's letter carries the grade block with a
       token that verifies against the delivery it rode on.
"""
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import asset_registry as ar
import customer_crm as crm
import issue_grading as ig

TEST_PAN = '4242 4242 4242 4242'  # Visa's public test number, no one's card
SECRET = 'unit-test-secret'


def _bare_db():
    conn = sqlite3.connect(':memory:')
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT UNIQUE, plan TEXT, status TEXT, join_date TEXT,"
        " square_customer_id TEXT, customer_no TEXT)")
    conn.execute(
        "CREATE TABLE revenue_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " subscriber_id INTEGER, customer_email TEXT, amount REAL,"
        " currency TEXT DEFAULT 'USD', status TEXT, transaction_id TEXT,"
        " source TEXT, created_at TEXT, cycle_no INTEGER)")
    conn.execute(
        "CREATE TABLE content_reservoir (id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, niche_topic TEXT, finished_newsletter TEXT,"
        " raw_newsletter TEXT, is_used INTEGER, sanitized_at TEXT,"
        " created_at TEXT)")
    conn.execute(
        "CREATE TABLE issue_ratings (id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, email TEXT, article_id INTEGER, rating INTEGER,"
        " created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    conn.commit()
    return conn


def _add_sub(conn, email):
    cur = conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date)"
        " VALUES (?, 'Standard', 'active', '2026-09-11T00:00:00Z')",
        (email,))
    conn.commit()
    return cur.lastrowid


def _deliver(conn, asset_id, email, log_id=1):
    ar.record_delivery(conn, asset_id, subscriber=email,
                       delivery_log_id=log_id)


class GradingModuleTests(unittest.TestCase):
    def setUp(self):
        self.conn = _bare_db()
        self.sid = _add_sub(self.conn, 'ada@example.com')

    def tearDown(self):
        self.conn.close()

    def test_ig1_token_round_trip_and_tamper(self):
        tok = ig.make_grade_token(SECRET, subscriber_id=self.sid,
                                  email='ada@example.com',
                                  asset_id='SLV-A-000001')
        payload = ig.verify_grade_token(SECRET, tok)
        self.assertEqual(payload['sid'], self.sid)
        self.assertEqual(payload['as'], 'SLV-A-000001')
        body, sig = tok.rsplit('.', 1)
        forged = body + '.' + ('0' * len(sig))
        self.assertIsNone(ig.verify_grade_token(SECRET, forged))
        self.assertIsNone(ig.verify_grade_token('wrong-secret', tok))
        self.assertIsNone(ig.verify_grade_token(SECRET, 'not-a-token'))

    def test_ig2_grade_requires_and_records_the_delivery(self):
        with self.assertRaises(ValueError):
            ig.record_grade(self.conn, subscriber_id=self.sid,
                            email='ada@example.com',
                            asset_id='SLV-A-000777', stars=5)
        _deliver(self.conn, 'SLV-A-000777', 'ada@example.com', log_id=42)
        out = ig.record_grade(self.conn, subscriber_id=self.sid,
                              email='ada@example.com',
                              asset_id='SLV-A-000777', stars=5, liked=1)
        self.assertTrue(out['created'])
        self.assertEqual(out['customer_no'], 'SLV-C-000001')
        self.assertEqual(out['issue_no'], 'SLV-ISSUE-0001')
        grade = ig.get_grade(self.conn, subscriber_id=self.sid,
                             asset_id='SLV-A-000777')
        self.assertEqual(grade['stars'], 5)
        self.assertEqual(grade['delivery_log_id'], 42)
        hist = crm.customer_history(self.conn, self.sid)
        self.assertIn('issue_graded',
                      [e['event_type'] for e in hist['events']])

    def test_ig3_regrade_updates_never_duplicates(self):
        _deliver(self.conn, 'SLV-A-000002', 'ada@example.com')
        ig.record_grade(self.conn, subscriber_id=self.sid,
                        email='ada@example.com', asset_id='SLV-A-000002',
                        stars=2, comment='too long this time')
        out = ig.record_grade(self.conn, subscriber_id=self.sid,
                              email='ada@example.com',
                              asset_id='SLV-A-000002', stars=4)
        self.assertFalse(out['created'])
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM issue_grades WHERE subscriber_id = ?",
            (self.sid,)).fetchone()[0]
        self.assertEqual(rows, 1)
        grade = ig.get_grade(self.conn, subscriber_id=self.sid,
                             asset_id='SLV-A-000002')
        self.assertEqual(grade['stars'], 4)
        self.assertEqual(grade['comment'], 'too long this time')

    def test_ig4_comment_card_guarded(self):
        _deliver(self.conn, 'SLV-A-000003', 'ada@example.com')
        ig.record_grade(self.conn, subscriber_id=self.sid,
                        email='ada@example.com', asset_id='SLV-A-000003',
                        stars=3,
                        comment=f'fine letter, card {TEST_PAN} on file')
        grade = ig.get_grade(self.conn, subscriber_id=self.sid,
                             asset_id='SLV-A-000003')
        self.assertNotIn('4242', grade['comment'])
        self.assertIn('REMOVED', grade['comment'])

    def test_ig5_tags_validate(self):
        _deliver(self.conn, 'SLV-A-000004', 'ada@example.com')
        ig.record_grade(self.conn, subscriber_id=self.sid,
                        email='ada@example.com', asset_id='SLV-A-000004',
                        tags=list(ig.TAGS.keys()))
        grade = ig.get_grade(self.conn, subscriber_id=self.sid,
                             asset_id='SLV-A-000004')
        self.assertEqual(set(grade['tags']), set(ig.TAGS.keys()))
        self.assertEqual(len(ig.TAGS), 8)
        with self.assertRaises(ValueError):
            ig.record_grade(self.conn, subscriber_id=self.sid,
                            email='ada@example.com',
                            asset_id='SLV-A-000004', tags=['meh'])

    def test_ig6_rating_block_and_placement(self):
        tok = ig.make_grade_token(SECRET, subscriber_id=self.sid,
                                  email='ada@example.com',
                                  asset_id='SLV-A-000001')
        block = ig.render_rating_block('https://silvius.world', tok)
        for n in range(1, 6):
            self.assertIn(f'&stars={n}', block)
        self.assertIn('&liked=1', block)
        self.assertIn('&liked=0', block)
        self.assertIn(tok, block)

        page = "<html><body><p>lead</p></body></html>"
        out = ig.inject_rating_block(page, block, placement='bottom')
        self.assertLess(out.find('silvius-grade-block'),
                        out.lower().find('</body>'))
        # never double-injected
        self.assertEqual(ig.inject_rating_block(out, block), out)

        piece = ("<div><img src='hero.jpg'><div>caption</div>"
                 "<p>body</p></div>")
        out_top = ig.inject_rating_block(piece, block, placement='top')
        self.assertLess(out_top.find('hero.jpg'),
                        out_top.find('silvius-grade-block'))
        self.assertLess(out_top.find('silvius-grade-block'),
                        out_top.find('<p>body</p>'))


class NinetyDayProfileTests(unittest.TestCase):
    """IG7 — James's own worked example: 90 days of grades, then the
    day-93 letter arrives in the customer's shape."""

    def setUp(self):
        self.conn = _bare_db()
        self.sid = _add_sub(self.conn, 'ninety@example.com')
        base = datetime(2026, 9, 11, tzinfo=timezone.utc)
        for day in range(90):
            asset = f'SLV-A-{1000 + day:06d}'
            _deliver(self.conn, asset, 'ninety@example.com',
                     log_id=day + 1)
            at = (base + timedelta(days=day)).strftime('%Y-%m-%dT%H:%M:%SZ')
            kwargs = {'stars': 4}
            if day >= 30:
                # From day 31 the pattern sets in: the photos grate,
                # the letters run long, the style still lands.
                if day % 3 == 0:
                    kwargs['tags'] = ['photo_disliked', 'too_long']
                    kwargs['comment'] = (
                        'Too long again, and I do not like the photo. '
                        'Too technical in the middle.')
                elif day % 3 == 1:
                    kwargs['tags'] = ['photo_disliked']
                else:
                    kwargs['tags'] = ['style_liked']
                    kwargs['stars'] = 5
            ig.record_grade(self.conn, subscriber_id=self.sid,
                            email='ninety@example.com', asset_id=asset,
                            at=at, **kwargs)

    def tearDown(self):
        self.conn.close()

    def test_ig7_profile_from_90_days(self):
        profile = ig.compute_profile(self.conn, self.sid)
        self.assertEqual(profile['grades_count'], 90)
        self.assertLess(profile['photo_affinity'], 0)
        self.assertEqual(profile['target_photo_count'], 1)
        self.assertEqual(profile['length_band'], 'short')
        self.assertEqual(profile['tag_counts']['photo_disliked'], 40)
        self.assertEqual(profile['tag_counts']['too_long'], 20)
        self.assertEqual(profile['tag_counts']['style_liked'], 20)
        themes = profile['comment_themes']
        self.assertEqual(themes['photo'], 20)
        self.assertEqual(themes['length'], 20)
        self.assertEqual(themes['technical'], 20)
        # stored on the retention record + readable via the CRM history
        stored = ig.stored_profile(self.conn, self.sid)
        self.assertEqual(stored['target_photo_count'], 1)
        hist = crm.customer_history(self.conn, self.sid)
        self.assertEqual(
            hist['preference_profile']['length_band'], 'short')
        shifts = [e for e in hist['events']
                  if e['event_type'] == 'preference_shift']
        self.assertGreaterEqual(len(shifts), 1)

    def test_ig7_day93_serve_differs(self):
        adj = ig.serve_adjustments(self.conn, self.sid)
        self.assertEqual(adj['photo_count'], 1)
        self.assertEqual(adj['length_band'], 'short')
        self.assertEqual(adj['based_on'], 90)

        import app as app_module
        para = ('Markets moved on the morning wire as traders weighed '
                'the latest figures from the exchange floor, with '
                'analysts noting the pattern held across every sector '
                'desk before noon and fund managers adjusting their '
                'books into the close of a volatile session. ')
        sections = [{'title': f'Wire {i}', 'link': '',
                     'raw_text': para * 2} for i in range(5)]
        default_html = app_module.generate_premium_newsletter_1920s_v11_0_6(
            sections, topic='Technology')
        shaped_html = app_module.generate_premium_newsletter_1920s_v11_0_6(
            sections, topic='Technology',
            photo_count=adj['photo_count'],
            length_band=adj['length_band'])
        # the default render carries the house 2-3 photographs...
        self.assertGreaterEqual(default_html.count('<img'), 2)
        # ...the day-93 render for THIS customer carries exactly one
        self.assertEqual(shaped_html.count('<img'), 1)
        # ...and runs shorter, as he kept telling us
        import re as _re
        words = lambda h: len(_re.sub(r'<[^>]+>', ' ', h).split())
        self.assertLess(words(shaped_html), words(default_html))


class CanonicalSchemaTests(unittest.TestCase):
    def test_ig10_db_schema_carries_grading_tables(self):
        from db import init_schema, get_connection
        path = os.path.join(tempfile.mkdtemp(prefix='ig-schema-'), 't.db')
        init_schema(path)
        conn = get_connection(path)
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertIn('issue_grades', tables)
            self.assertIn('customer_preferences', tables)
        finally:
            conn.close()

    def test_ig9_legacy_fold_in(self):
        conn = _bare_db()
        try:
            _add_sub(conn, 'legacy@example.com')
            conn.execute(
                "INSERT INTO issue_ratings (email, article_id, rating)"
                " VALUES ('legacy@example.com', 15, 5)")
            conn.execute(
                "INSERT INTO issue_ratings (email, article_id, rating)"
                " VALUES ('legacy@example.com', 16, 2)")
            conn.commit()
            self.assertEqual(ig.migrate_legacy_ratings(conn), 2)
            ig.migrate_legacy_ratings(conn)  # second pass: no new rows
            rows = conn.execute(
                "SELECT COUNT(*) FROM issue_grades"
                " WHERE source = 'legacy'").fetchone()[0]
            self.assertEqual(rows, 2)
            grade = ig.get_grade(conn, email='legacy@example.com',
                                 article_id=15)
            self.assertEqual(grade['stars'], 5)
        finally:
            conn.close()


class GradingBlueprintTests(unittest.TestCase):
    def setUp(self):
        stub = types.ModuleType('app')
        stub._check_rate_limit = lambda key: True
        stub._admin_key_valid = (
            lambda req: (req.headers.get('X-Admin-Key') or '') == 'test-key')
        stub.TOKEN_SECRET = SECRET
        self._real_app = sys.modules.get('app')
        sys.modules['app'] = stub
        self._tmpdir = tempfile.mkdtemp(prefix='ig-bp-')
        self.db_path = os.path.join(self._tmpdir, 't.db')
        os.environ['SILVIUS_DB_PATH'] = self.db_path
        from db import init_schema, get_connection
        init_schema(self.db_path)
        conn = get_connection(self.db_path)
        try:
            cur = conn.execute(
                "INSERT INTO subscribers (email, plan, status, join_date)"
                " VALUES ('ada@example.com', 'Standard', 'active',"
                " '2026-12-01T00:00:00Z')")
            self.sid = cur.lastrowid
            conn.execute(
                "INSERT INTO content_reservoir (id, niche_topic,"
                " finished_newsletter) VALUES (15, 'Tech',"
                " '<p>Body</p>')")
            conn.execute(
                "INSERT INTO subscriber_issues (email, article_id)"
                " VALUES ('ada@example.com', 15)")
            conn.commit()
        finally:
            conn.close()
        from flask import Flask
        from blueprints.grading import grading_bp
        app = Flask(__name__)
        app.register_blueprint(grading_bp)
        self.client = app.test_client()
        self.token = ig.make_grade_token(
            SECRET, subscriber_id=self.sid, email='ada@example.com',
            article_id=15)

    def tearDown(self):
        if self._real_app is not None:
            sys.modules['app'] = self._real_app
        else:
            sys.modules.pop('app', None)
        os.environ.pop('SILVIUS_DB_PATH', None)

    def test_ig8_end_to_end(self):
        # one-tap star records on landing
        page = self.client.get(f'/grade?t={self.token}&stars=5')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Recorded', page.data)
        state = self.client.get(f'/api/grade/state?token={self.token}')
        self.assertEqual(state.get_json()['grade']['stars'], 5)

        # the comment + tags update the SAME grade row
        form = self.client.post('/api/grade-form', data={
            't': self.token, 'comment': 'Loved the style, too long.',
            'tags': ['style_liked', 'too_long']})
        self.assertEqual(form.status_code, 200)
        state = self.client.get(f'/api/grade/state?token={self.token}')
        grade = state.get_json()['grade']
        self.assertEqual(grade['stars'], 5)
        self.assertEqual(grade['comment'], 'Loved the style, too long.')
        self.assertEqual(set(grade['tags']), {'style_liked', 'too_long'})

        # JSON API path
        out = self.client.post('/api/grade', json={
            'token': self.token, 'liked': 1})
        self.assertEqual(out.status_code, 200)
        self.assertFalse(out.get_json()['created'])
        bad = self.client.post('/api/grade', json={'token': 'forged.x'})
        self.assertEqual(bad.status_code, 401)

        # the legacy surface: writes the new system, mirrors the old
        r1 = self.client.post('/api/rate-issue', json={
            'email': 'ada@example.com', 'article_id': 15, 'rating': 5})
        self.assertEqual(r1.get_json(), {'ok': True, 'count': 1})
        r2 = self.client.post('/api/rate-issue', json={
            'email': 'ada@example.com', 'article_id': 15, 'rating': 4})
        self.assertEqual(r2.get_json(), {'ok': True, 'count': 1})
        conn = sqlite3.connect(self.db_path)
        try:
            legacy = conn.execute(
                "SELECT rating FROM issue_ratings"
                " WHERE email = 'ada@example.com'").fetchone()
            self.assertEqual(legacy[0], 4)
        finally:
            conn.close()

        # admin reads demand the house key
        self.assertEqual(self.client.get('/api/admin/grades').status_code,
                         401)
        admin = self.client.get('/api/admin/grades',
                                headers={'X-Admin-Key': 'test-key'})
        self.assertEqual(admin.status_code, 200)
        self.assertGreaterEqual(admin.get_json()['count'], 1)
        pref = self.client.get(f'/api/admin/preferences/{self.sid}',
                               headers={'X-Admin-Key': 'test-key'})
        self.assertEqual(pref.status_code, 200)
        self.assertEqual(
            pref.get_json()['serve_adjustments']['based_on'], 1)


class AppEngineAuditTests(unittest.TestCase):
    """IG11/IG12 — the real app module: template shape + the send
    choke point's injection."""

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.temp_dir.name, 'test.db')
        cls._saved_env = {k: os.environ.get(k) for k in
                          ('SILVIUS_DB_PATH', 'DB_PATH')}
        import db as _dbmod
        cls._saved_db_path = _dbmod.DB_PATH
        # app.py resolves its book from SILVIUS_DB_PATH alone, while
        # db.py honours SILVIUS_DB_PATH first too — set BOTH so the
        # app, the gates, and this test all open the same temp book
        # (the household suite's db.DB_PATH assignment, applied to
        # the env app.py actually reads).
        os.environ['SILVIUS_DB_PATH'] = cls.db_path
        os.environ['DB_PATH'] = cls.db_path
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        os.environ['SKIP_INIT_SEED'] = '1'
        import importlib
        import db as db_module
        db_module.DB_PATH = cls.db_path  # db.py caches its path at import
        import app as app_module
        cls.app_module = importlib.reload(app_module)

    @classmethod
    def tearDownClass(cls):
        # Restore the shared process state (env + db.py's cached
        # path + the app module's book) so later suites in the same
        # pytest process are unaffected by this class's temp book.
        for key, val in cls._saved_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        import importlib
        import db as db_module
        db_module.DB_PATH = cls._saved_db_path
        try:
            importlib.reload(cls.app_module)
        except Exception:
            pass
        cls.temp_dir.cleanup()

    def test_ig11_template_shape(self):
        app_module = self.app_module
        para = ('Markets moved on the morning wire as traders weighed '
                'the latest figures from the exchange floor, with '
                'analysts noting the pattern held across every sector '
                'desk before noon and fund managers adjusting their '
                'books into the close of a volatile session. ')
        sections = [{'title': f'Wire {i}', 'link': '',
                     'raw_text': para * 2} for i in range(5)]
        html = app_module.generate_premium_newsletter_1920s_v11_0_6(
            sections, topic='Technology')
        # hero photo on top: the first image precedes the narrative
        self.assertLess(html.find('<img'), html.find('float:left'))
        # 2-3 photographs, scaled to length (long piece -> 3)
        self.assertEqual(html.count('<img'), 3)
        # a short piece scales down to 2
        short = app_module.generate_premium_newsletter_1920s_v11_0_6(
            [{'title': 'Brief', 'link': '', 'raw_text': 'Short wire.'}],
            topic='Technology')
        self.assertEqual(short.count('<img'), 2)

        # v11.0.5: margin wrapper + photographs (was full-bleed, 1)
        v11 = app_module.generate_premium_newsletter_v11_0_5(
            [{'title': f'Story {i}'} for i in range(7)],
            topic='Technology')
        self.assertIn('max-width:700px; margin:0 auto', v11)
        self.assertGreaterEqual(v11.count('<img'), 2)

    def test_ig12_send_choke_point_injects_block(self):
        app_module = self.app_module
        app_module.execute_sql(
            "INSERT OR IGNORE INTO subscribers (email, plan, status)"
            " VALUES ('grader@example.com', 'standard', 'active')",
            commit=True)
        captured = {}

        class _Emails:
            def send(self, payload):
                captured.update(payload)
                return {'id': 'test-msg'}

        class _Resend:
            emails = _Emails()

        old_client = getattr(app_module, 'resend_client', None)
        app_module.resend_client = _Resend()
        try:
            piece = ("<html><body><p>A letter long enough to carry "
                     "a real grade: markets, wires, and the morning "
                     "desk in full.</p></body></html>")
            ok = app_module.delivery_agent_send(
                'grader@example.com', 'Silvius Intel: Tech', piece)
        finally:
            app_module.resend_client = old_client
        self.assertTrue(ok)
        sent_html = captured['html']
        self.assertIn('silvius-grade-block', sent_html)
        self.assertIn('/grade?t=', sent_html)
        # the token in the letter verifies, and names this customer
        import re as _re
        token = _re.search(r'/grade\?t=([A-Za-z0-9_\-.=]+)', sent_html)
        self.assertIsNotNone(token)
        payload = ig.verify_grade_token(app_module.TOKEN_SECRET,
                                        token.group(1))
        self.assertIsNotNone(payload)
        self.assertEqual(payload['em'], 'grader@example.com')
        self.assertTrue(payload['as'].startswith('SLV-A-'))
        # ...and the grade it carries is accepted against the
        # delivery record this very send wrote
        conn = sqlite3.connect(self.db_path)
        try:
            out = ig.record_grade(
                conn, subscriber_id=payload['sid'],
                email='grader@example.com', asset_id=payload['as'],
                stars=5, liked=1)
            self.assertTrue(out['created'])
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
