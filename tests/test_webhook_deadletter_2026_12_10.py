"""Webhook dead-letter sweep — Fix-It-All Desk A (2026-12-10).

The hole: webhooks routed events with no RECEIVED log to compare
against PROCESSED markers, so an event that arrived and fell out of
routing was invisible. This suite covers webhook_deadletter.py:

  W1  received + processed inside the threshold sweeps clean.
  W2  received, never processed, older than the threshold = orphan,
      with its age; a fresh unprocessed event is in-flight, not an
      orphan.
  W3  a processed-with-error event is reported alongside orphans.
  W4  recording is idempotent per (source, event id): a provider
      retry does not duplicate the row; events without a provider
      id fall back to a stable content hash.
  W5  the CLI runs against a lab book file: exit 0 clean, exit 3
      with orphans, JSON shape carries the report line.
  W6  db.py canonical schema carries webhook_events.
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import webhook_deadletter as dl

T0 = '2026-12-10T05:00:00Z'


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')

    def tearDown(self):
        self.conn.close()

    def test_w1_clean(self):
        dl.record_received(self.conn, 'square', 'evt-1',
                           'payment.updated', at=T0)
        ok = dl.mark_processed(self.conn, 'square', 'evt-1',
                               status='routed', at=T0)
        self.assertTrue(ok)
        out = dl.sweep(self.conn, now='2026-12-10T06:00:00Z')
        self.assertEqual(out['orphans'], [])
        self.assertEqual(out['processed_count'], 1)
        self.assertIn('clean', out['line'])

    def test_w2_orphan_vs_in_flight(self):
        dl.record_received(self.conn, 'square', 'evt-old',
                           'payment.updated', at=T0)
        dl.record_received(self.conn, 'resend', 'evt-new',
                           'email.delivered', at='2026-12-10T05:55:00Z')
        out = dl.sweep(self.conn, now='2026-12-10T06:00:00Z',
                       threshold_min=15)
        self.assertEqual([o['event_id'] for o in out['orphans']],
                         ['evt-old'])
        self.assertEqual(out['orphans'][0]['age_min'], 60.0)
        self.assertEqual(out['in_flight_count'], 1)

    def test_w3_errored_reported(self):
        dl.record_received(self.conn, 'square', 'evt-err',
                           'payment.updated', at=T0)
        dl.mark_processed(self.conn, 'square', 'evt-err',
                          status='error', detail='boom', at=T0)
        out = dl.sweep(self.conn, now='2026-12-10T06:00:00Z')
        self.assertEqual([e['event_id'] for e in out['errored']],
                         ['evt-err'])
        self.assertEqual(out['orphans'], [])

    def test_w4_idempotent_and_hash_fallback(self):
        dl.record_received(self.conn, 'square', 'evt-1',
                           'payment.updated', at=T0)
        dl.record_received(self.conn, 'square', 'evt-1',
                           'payment.updated', at=T0)
        dl.record_received(self.conn, 'resend', None, 'email.bounced',
                           raw='payload-a', at=T0)
        dl.record_received(self.conn, 'resend', None, 'email.bounced',
                           raw='payload-a', at=T0)
        n = self.conn.execute(
            "SELECT COUNT(*) FROM webhook_events").fetchone()[0]
        self.assertEqual(n, 2)
        row = self.conn.execute(
            "SELECT event_id FROM webhook_events WHERE source='resend'"
        ).fetchone()
        self.assertTrue(row[0].startswith('hash-'))

    def test_w6_db_schema(self):
        import db as db_module
        self.assertIn('webhook_events', db_module.CANONICAL_TABLES)


class CliTests(unittest.TestCase):
    def _book(self, with_orphan):
        fd, path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        conn = sqlite3.connect(path)
        dl.record_received(conn, 'square', 'evt-cli',
                           'payment.updated', at=T0)
        if not with_orphan:
            dl.mark_processed(conn, 'square', 'evt-cli',
                              status='routed', at=T0)
        conn.close()
        return path

    def _run(self, path):
        return subprocess.run(
            [sys.executable,
             os.path.join(REPO_ROOT, 'webhook_deadletter.py'),
             '--db', path, '--json'],
            capture_output=True, text=True, cwd=REPO_ROOT)

    def test_w5_cli_clean_and_orphan_exits(self):
        clean = self._book(with_orphan=False)
        try:
            r = self._run(clean)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)['orphans'], [])
        finally:
            os.unlink(clean)
        dirty = self._book(with_orphan=True)
        try:
            r = self._run(dirty)
            self.assertEqual(r.returncode, 3, r.stderr)
            body = json.loads(r.stdout)
            self.assertEqual(len(body['orphans']), 1)
            self.assertIn('dead-letter', body['line'])
        finally:
            os.unlink(dirty)


if __name__ == '__main__':
    unittest.main(verbosity=2)
