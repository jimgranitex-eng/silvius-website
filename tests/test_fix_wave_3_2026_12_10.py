"""Fix Wave 3 (Leg 10) — CC-3 verify code + T360-4 hero rotation.

CC-3: a verify code (SLV-ISSUE-####) resolves to exactly the registry
record it was minted for; a supplied asset that does not match fails;
unknown/invalid codes fail distinctly; resolution never leaks PII.

T360-4: pool hygiene collapses the DEF-1/TECH-5 double slot to one
photograph; per-subscriber rotation never re-serves a hero the
subscriber just saw while an unseen pool photograph remains, and
falls back to least-recently-seen when the whole pool was seen.
"""
import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asset_registry as ar
import customer_crm as crm
import hero_rotation as hr
import verify_code as vc

DEF1 = ('https://images.unsplash.com/photo-1451187580459-43490279c0fa'
        '?q=80&w=600&img_id=DEF-1')
TECH5 = ('https://images.unsplash.com/photo-1451187580459-43490279c0fa'
         '?q=80&w=600&img_id=TECH-5')
OTHER = ('https://images.unsplash.com/photo-1504384308090-c894fdcc538d'
         '?q=80&w=600&img_id=DEF-2')


def _book():
    conn = sqlite3.connect(':memory:')
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY,"
        " email TEXT, customer_no TEXT)")
    conn.execute(
        "INSERT INTO subscribers (id, email) VALUES (1, 'a@example.com')")
    conn.commit()
    crm.ensure_tables(conn)
    ar.ensure_tables(conn)
    return conn


class VerifyCodeTests(unittest.TestCase):
    def setUp(self):
        self.conn = _book()
        asset = ar.register_asset(
            self.conn, kind='issue', reservoir_id=77,
            topic='General', title='A Piece',
            text_html='<p>hello world this is the piece</p>',
            image_ref=DEF1)
        self.asset_id = asset['asset_id'] if isinstance(asset, dict) else asset
        issue = crm.register_piece_issue(self.conn, self.asset_id,
                                         subject='A Piece')
        self.issue_no = issue['issue_no']
        crm.note_piece_recipient(self.conn, self.asset_id)

    def test_code_resolves_to_its_registry_record(self):
        status, payload = vc.resolve_verify(
            self.conn, vc.format_verify_code(self.issue_no))
        self.assertEqual(status, 'ok')
        self.assertTrue(payload['verified'])
        self.assertEqual(payload['asset_id'], self.asset_id)
        self.assertEqual(payload['recipient_count'], 1)
        self.assertIsNotNone(payload['asset'])
        self.assertEqual(payload['asset']['reservoir_id'], 77)
        self.assertTrue(payload['asset']['text_sha256'])
        # No PII in a resolution, ever.
        self.assertNotIn('a@example.com', str(payload))

    def test_matching_asset_param_passes(self):
        status, _ = vc.resolve_verify(
            self.conn, vc.format_verify_code(self.issue_no),
            asset_id=self.asset_id)
        self.assertEqual(status, 'ok')

    def test_mismatched_asset_fails_binding(self):
        status, _ = vc.resolve_verify(
            self.conn, vc.format_verify_code(self.issue_no),
            asset_id='SLV-A-999999')
        self.assertEqual(status, 'mismatch')

    def test_unknown_and_invalid_codes(self):
        self.assertEqual(vc.resolve_verify(self.conn, 'SLV-ISSUE-9999')[0],
                         'not_found')
        self.assertEqual(vc.resolve_verify(self.conn, 'hello')[0], 'invalid')
        self.assertEqual(vc.resolve_verify(self.conn, '42')[0], 'invalid')

    def test_verify_url_and_stamp_line_carry_the_code(self):
        url = vc.verify_url('https://silvius.world/', self.issue_no)
        self.assertEqual(
            url, f'https://silvius.world/verify/'
                 f'{vc.format_verify_code(self.issue_no)}')
        stamp = crm.piece_stamp(self.conn, self.asset_id, subscriber_id=1)
        line = vc.stamp_line_with_verify(stamp, 'https://silvius.world')
        self.assertIn('Verify: ' + url, line)
        self.assertIn(vc.format_verify_code(self.issue_no), line)


class HeroRotationTests(unittest.TestCase):
    def test_double_slot_collapses_to_one_photograph(self):
        self.assertEqual(hr.dedupe_pool([DEF1, TECH5, OTHER]),
                         [DEF1, OTHER])
        self.assertEqual(hr.hero_identity(DEF1), hr.hero_identity(TECH5))

    def test_unseen_photograph_wins(self):
        recent = [hr.hero_identity(DEF1)]
        self.assertEqual(hr.choose_hero([DEF1, OTHER], recent), OTHER)

    def test_all_seen_picks_least_recently_seen(self):
        recent = [hr.hero_identity(OTHER), hr.hero_identity(DEF1)]
        # DEF-1 was seen longer ago (deeper in the most-recent-first list)
        self.assertEqual(hr.choose_hero([DEF1, OTHER], recent), DEF1)

    def test_empty_pool(self):
        self.assertIsNone(hr.choose_hero([], []))

    def test_history_from_subscriber_issues(self):
        conn = _book()
        conn.execute(
            "CREATE TABLE IF NOT EXISTS subscriber_issues ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, subscriber_id INTEGER,"
            " email TEXT, article_id INTEGER, issue_number INTEGER,"
            " subject TEXT, content TEXT, sent_at TEXT,"
            " status TEXT DEFAULT 'sent', grade TEXT,"
            " created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        conn.execute(
            "INSERT INTO subscriber_issues (email, content) VALUES (?, ?)",
            ('a@example.com', f'<p>x</p><img src="{DEF1}">'))
        conn.commit()
        recent = hr.recent_hero_identities(conn, email='a@example.com')
        self.assertEqual(recent, [hr.hero_identity(DEF1)])
        pick = hr.hero_for_subscriber(conn, [DEF1, OTHER],
                                      email='a@example.com')
        self.assertEqual(pick, OTHER)


if __name__ == '__main__':
    unittest.main()
