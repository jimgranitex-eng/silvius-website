import sqlite3
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'empire_customers.db')

SCHEMA_VERSION = 1


def init_db(path):
    conn = sqlite3.connect(path)
    cur = conn.cursor()

    # Schema version tracking
    cur.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')

    # app settings
    cur.execute('''
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    ''')

    # subscribers (CRM)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            plan TEXT,
            join_date TEXT,
            last_engaged TEXT,
            status TEXT,
            topic_preference TEXT,
            verified_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # delivery logs (durable audit)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS delivery_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            target_email TEXT,
            subject TEXT,
            topic TEXT,
            source TEXT,
            referrer TEXT,
            status TEXT,
            provider_response TEXT,
            timestamp INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # content reservoir (newsletter storage)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            raw_newsletter TEXT,
            raw_source_data TEXT,
            sanitized_at TEXT,
            is_used INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # legal reviews (optional)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS legal_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER,
            topic TEXT,
            original_title TEXT,
            display_title TEXT,
            source_url TEXT,
            source_domain TEXT,
            image_mode TEXT,
            text_mode TEXT,
            status TEXT,
            auto_approved INTEGER DEFAULT 0,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
        )
    ''')

    # agent audit trail
    cur.execute(
        "CREATE TABLE IF NOT EXISTS agent_audit ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "timestamp TEXT, agent TEXT, task TEXT, source TEXT, "
        "output TEXT, compliance TEXT, reason TEXT)"
    )

    # agent shifts (workforce management)
    cur.execute(
        "CREATE TABLE IF NOT EXISTS agent_shifts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "agent_id TEXT, division TEXT, specialty TEXT, "
        "clock_in TEXT, clock_out TEXT, tasks_count INTEGER DEFAULT 0, "
        "conversions INTEGER DEFAULT 0, performance_score REAL DEFAULT 0, "
        "status TEXT)"
    )

    # issue ratings (reader feedback)
    cur.execute(
        "CREATE TABLE IF NOT EXISTS issue_ratings ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "email TEXT, article_id INTEGER, rating INTEGER, "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )

    # system logs
    cur.execute(
        "CREATE TABLE IF NOT EXISTS system_logs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "level TEXT, message TEXT, "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )

    # user vault (delivered content archive)
    cur.execute(
        "CREATE TABLE IF NOT EXISTS user_vault ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "subscriber_email TEXT, reservoir_id INTEGER, "
        "plan_tier TEXT, vault_html TEXT, delivered_at TEXT)"
    )

    # schema migration tracking
    cur.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, "
        "applied_at TEXT DEFAULT CURRENT_TIMESTAMP, "
        "description TEXT)"
    )

    # Record this migration
    cur.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, description) VALUES (?, ?)",
        (SCHEMA_VERSION, "Initial consolidated schema v1")
    )

    conn.commit()
    conn.close()


if __name__ == '__main__':
    init_db(DB_PATH)
    print("Initialized DB at " + DB_PATH + " (schema version " + str(SCHEMA_VERSION) + ")")
