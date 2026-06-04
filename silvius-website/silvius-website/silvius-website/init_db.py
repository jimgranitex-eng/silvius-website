import sqlite3
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'empire_customers.db')


def init_db(path):
    conn = sqlite3.connect(path)
    cur = conn.cursor()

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

    conn.commit()
    conn.close()


if __name__ == '__main__':
    init_db(DB_PATH)
    print(f"Initialized DB at {DB_PATH}")
