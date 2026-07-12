"""
Tests for the unified database module.
"""
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestDatabaseSchema(unittest.TestCase):
    """Test unified schema initialization and data operations."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'test.db')

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_init_schema_creates_all_tables(self):
        from db import init_schema, get_connection
        init_schema(self.db_path)
        conn = get_connection(self.db_path)
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        conn.close()

        expected = [
            'agent_audit', 'agent_shifts', 'app_settings', 'content_reservoir',
            'delivery_logs', 'issue_ratings', 'legal_reviews', 'revenue_ledger',
            'schema_migrations', 'subscribers', 'system_logs', 'user_vault',
        ]
        for table in expected:
            self.assertIn(table, tables, f"Missing table: {table}")

    def test_init_schema_is_idempotent(self):
        from db import init_schema
        init_schema(self.db_path)
        # Should not raise on second call
        init_schema(self.db_path)

    def test_wal_mode_enabled(self):
        from db import init_schema, get_connection
        init_schema(self.db_path)
        conn = get_connection(self.db_path)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        conn.close()
        self.assertEqual(mode, 'wal')

    def test_execute_sql_crud(self):
        from db import init_schema, execute_sql, fetch_one, scalar
        init_schema(self.db_path)

        execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES (?, ?, ?)",
            ('test@example.com', 'trial', 'active'),
            commit=True,
        )

        row = fetch_one("SELECT email, plan FROM subscribers WHERE email = ?", ('test@example.com',), self.db_path)
        self.assertIsNotNone(row)
        self.assertEqual(row['email'], 'test@example.com')
        self.assertEqual(row['plan'], 'trial')

        count = scalar("SELECT COUNT(*) FROM subscribers", db_path=self.db_path)
        self.assertEqual(count, 1)

    def test_fetch_one_returns_none_when_empty(self):
        from db import init_schema, fetch_one
        init_schema(self.db_path)
        row = fetch_one("SELECT * FROM subscribers WHERE email = ?", ('nobody@example.com',), self.db_path)
        self.assertIsNone(row)

    def test_execute_sql_with_fetch_lastrowid(self):
        from db import init_schema, execute_sql
        init_schema(self.db_path)
        rowid = execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used) VALUES (?, ?, 0)",
            ('Test', '<p>Hello</p>'),
            commit=True,
            fetch_lastrowid=True,
            db_path=self.db_path,
        )
        self.assertIsNotNone(rowid)
        self.assertGreater(rowid, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
