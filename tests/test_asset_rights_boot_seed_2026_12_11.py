"""
Asset-Rights Boot Seed (2026-12-11) — the last welcome-send blocker.

Root cause (CUSTOMER-JOURNEY-REWALK-2026-12-10.md, final re-walk
addendum): every welcome send on the live book was refused at the
asset gate (refused_asset_gate) because the live book's asset_rights
table was never seeded. Seeding was a stated deploy precondition
executed only by scripts/backfill_asset_registry.py — a local-DB
script, and no admin endpoint exists — so on Render's fresh-boot
books the precondition could never run.

The fix: ensure_basic_tables' boot convergence seeds asset_rights
from the shipped asset_rights_seed.json whenever the table is empty,
through the backfill's own loader
(asset_registry.seed_rights_from_seed_file — one implementation).
The legal gate itself is unchanged and keeps refusing unrecorded
images.

 1. Fresh empty DB -> boot -> asset_rights holds the seed file's
    full record -> a welcome serve carrying an Unsplash hero PASSES
    the asset gate and the letter sends.
 2. Boot on an already-seeded DB -> no duplicates, no change.
 3. Seed file absent -> boot still succeeds, the gate still refuses
    (fail-closed preserved).
"""
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='asset-boot-seed-')
_DB_A = os.path.join(_TMP, 'fresh.db')      # tests 1 + 2
_DB_B = os.path.join(_TMP, 'noseed.db')     # test 3
_SEED_PATH = os.path.join(REPO_ROOT, 'asset_rights_seed.json')

with open(_SEED_PATH, encoding='utf-8') as _fh:
    _SEED = json.load(_fh)
_EXPECTED_TOTAL = len(_SEED.get('rights', [])) + len(_SEED.get('barred', []))
_EXPECTED_UNSPLASH = len([e for e in _SEED.get('rights', [])
                          if e.get('kind') == 'unsplash'])


def _boot(db_path):
    """One boot: point db.py at db_path and reload the app (module
    load runs ensure_basic_tables — the boot path under test)."""
    os.environ['DB_PATH'] = db_path
    os.environ['SILVIUS_DB_PATH'] = db_path
    os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
    os.environ['SKIP_INIT_SEED'] = '1'
    import db as db_module
    importlib.reload(db_module)
    import app as app_module
    importlib.reload(app_module)
    return app_module


def _rights_rows(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT ref_key, kind, licence, basis, manifest_ref, "
            "recorded_at FROM asset_rights ORDER BY ref_key").fetchall()
    finally:
        conn.close()


def _seed_article(app_module, topic, marker):
    app_module.execute_sql(
        "INSERT INTO content_reservoir "
        "(niche_topic, finished_newsletter, is_used) VALUES (?, ?, 0)",
        (topic, f'<p>{marker}</p>'), commit=True)


class TestBootSeedsRights(unittest.TestCase):
    """Acceptance 1 + 2: a fresh book boots seeded; a re-boot is a
    no-op. NO manual rights seeding anywhere in this class — the
    boot itself must do what the tests used to do by hand."""

    @classmethod
    def setUpClass(cls):
        cls.app_module = _boot(_DB_A)
        cls.client = cls.app_module.app.test_client()

    def test_1_fresh_boot_seeds_the_full_record(self):
        rows = _rights_rows(_DB_A)
        self.assertEqual(len(rows), _EXPECTED_TOTAL)
        kinds = {}
        for _ref, kind, _lic, _basis, _man, _at in rows:
            kinds[kind] = kinds.get(kind, 0) + 1
        self.assertEqual(kinds.get('unsplash'), _EXPECTED_UNSPLASH)
        # The barred publisher class is on the record too.
        self.assertIn('publisher-images', {r[0] for r in rows})
        # The gate's own read sees the record, incl. a seed photo.
        ids = self.app_module._rights_recorded_photo_ids()
        self.assertIsNotNone(ids)
        a_seed_photo = next(e['ref_key'] for e in _SEED['rights']
                            if e['kind'] == 'unsplash')
        self.assertIn(a_seed_photo, ids)

    def test_1_welcome_serve_with_unsplash_hero_sends(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        try:
            _seed_article(self.app_module, 'Food', 'BOOT-SEED-WELCOME')
            resp = self.client.post('/start-trial', json={
                'email': 'bootseed@example.com', 'topic': 'Food'})
            self.assertEqual(resp.status_code, 200,
                             resp.get_data(as_text=True))
            self.assertTrue(resp.get_json().get('ok'))
        finally:
            os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        row = self.app_module.fetch_one(
            "SELECT status FROM delivery_logs "
            "WHERE target_email = 'bootseed@example.com' "
            "AND status = 'refused_asset_gate' LIMIT 1")
        self.assertIsNone(row)

    def test_2_second_boot_changes_nothing(self):
        before = _rights_rows(_DB_A)
        # ensure_basic_tables IS the boot routine (module load calls
        # it); run it twice more against the seeded book.
        self.app_module.ensure_basic_tables()
        self.app_module.ensure_basic_tables()
        after = _rights_rows(_DB_A)
        self.assertEqual(before, after)
        self.assertEqual(len(after), _EXPECTED_TOTAL)


class TestMissingSeedFileFailsClosed(unittest.TestCase):
    """Acceptance 3: no seed file -> boot succeeds, record stays
    empty, and the gate still refuses the photographed welcome."""

    @classmethod
    def setUpClass(cls):
        import asset_registry as ar
        cls._ar = ar
        cls._real_seed_file = ar.SEED_FILE
        ar.SEED_FILE = os.path.join(_TMP, 'asset_rights_seed.ABSENT.json')
        try:
            cls.app_module = _boot(_DB_B)
        finally:
            # The boot already happened under the patched path; the
            # constant is restored so neighbours see the real file.
            ar.SEED_FILE = cls._real_seed_file
        cls.client = cls.app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        # Leave the process pointing at the seeded book for any
        # neighbour suite that boots after this one.
        _boot(_DB_A)

    def test_3_boot_succeeds_with_no_seed_file(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)

    def test_3_record_stays_empty_and_gate_refuses(self):
        conn = sqlite3.connect(_DB_B)
        try:
            n = conn.execute(
                "SELECT COUNT(*) FROM asset_rights").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n, 0)
        self.assertIsNone(self.app_module._rights_recorded_photo_ids())
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        try:
            _seed_article(self.app_module, 'Food', 'NO-SEED-WELCOME')
            resp = self.client.post('/start-trial', json={
                'email': 'noseed@example.com', 'topic': 'Food'})
            self.assertEqual(resp.status_code, 503,
                             resp.get_data(as_text=True))
            self.assertEqual(resp.get_json().get('error'),
                             'welcome_send_failed')
        finally:
            os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        row = self.app_module.fetch_one(
            "SELECT provider_response FROM delivery_logs "
            "WHERE target_email = 'noseed@example.com' "
            "AND status = 'refused_asset_gate' "
            "ORDER BY id DESC LIMIT 1")
        self.assertIsNotNone(row)
        self.assertIn('not on the rights record',
                      row['provider_response'] or '')


if __name__ == '__main__':
    unittest.main()
