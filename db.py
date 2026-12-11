"""
Unified database layer for Silvius Empire.
Single source of truth for schema, connection management, and WAL mode.

All modules should import from this file instead of defining their own
schema or opening raw sqlite3 connections.
"""
import os
import sqlite3
import logging
from typing import Optional, Any, List, Dict

logger = logging.getLogger('silvius.db')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH: str = os.environ.get('SILVIUS_DB_PATH', os.environ.get('DB_PATH', os.path.join(BASE_DIR, 'silvius_data.db')))

SCHEMA_VERSION: int = 3  # v3 adds support_* tables for Mini-Bot (90% auto-handle)

# =============================================================================
# CANONICAL SCHEMA — Single source of truth (superset of all previous versions)
# =============================================================================
CANONICAL_TABLES: Dict[str, str] = {
    'app_settings': '''
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    ''',
    'subscribers': '''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            plan TEXT,
            join_date TEXT,
            last_newsletter_sent_at TEXT,
            last_engaged TEXT,
            status TEXT,
            topic_preference TEXT,
            trial_expires_at TEXT,
            verified_at TEXT,
            timezone TEXT,
            preferred_delivery_time TEXT,
            ab_version TEXT DEFAULT 'v1',
            square_customer_id TEXT,
            square_subscription_id TEXT,
            customer_no TEXT,
            period_ends_at TEXT,
            past_due_since TEXT,
            cancelled_at TEXT,
            cancel_reason TEXT,
            language TEXT,
            preferred_frequency TEXT,
            lane TEXT,
            tier TEXT,
            country TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'subscriber_cancellations': '''
        CREATE TABLE IF NOT EXISTS subscriber_cancellations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER,
            email TEXT,
            cancelled_by TEXT,
            reason TEXT,
            source TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'delivery_logs': '''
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
            article_id INTEGER,
            timestamp INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'content_reservoir': '''
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            raw_source_data TEXT,
            raw_newsletter TEXT,
            sanitized_at TEXT,
            language TEXT,
            lane TEXT,
            hero_image_url TEXT,
            issue_no INTEGER,
            blueprint TEXT,
            fingerprint TEXT,
            is_used INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'legal_reviews': '''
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
            compliance_score REAL DEFAULT 0,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
        )
    ''',
    'agent_audit': '''
        CREATE TABLE IF NOT EXISTS agent_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            agent TEXT,
            task TEXT,
            source TEXT,
            output TEXT,
            compliance INTEGER,
            reason TEXT,
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            cost REAL DEFAULT 0
        )
    ''',
    'agent_shifts': '''
        CREATE TABLE IF NOT EXISTS agent_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT,
            division TEXT,
            specialty TEXT,
            clock_in TEXT,
            clock_out TEXT,
            tasks_count INTEGER DEFAULT 0,
            conversions INTEGER DEFAULT 0,
            performance_score REAL DEFAULT 0,
            status TEXT DEFAULT 'active'
        )
    ''',
    'system_logs': '''
        CREATE TABLE IF NOT EXISTS system_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            level TEXT,
            message TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'revenue_ledger': '''
        CREATE TABLE IF NOT EXISTS revenue_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER,
            customer_email TEXT,
            amount REAL,
            currency TEXT DEFAULT 'USD',
            status TEXT,
            transaction_id TEXT,
            source TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'issue_ratings': '''
        CREATE TABLE IF NOT EXISTS issue_ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            article_id INTEGER,
            rating INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'user_vault': '''
        CREATE TABLE IF NOT EXISTS user_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_email TEXT,
            reservoir_id INTEGER,
            plan_tier TEXT,
            vault_html TEXT,
            delivered_at TEXT,
            delivery_log_id INTEGER,
            asset_id TEXT
        )
    ''',
    # CANONICAL subscriber_issues (Fix-It-All Desk D, T360-2): the
    # RICH shape is canonical, extended with the simple shape's
    # columns. Module of record: customer_truth.py
    # (ensure_subscriber_issues converges older books additively).
    'subscriber_issues': '''
        CREATE TABLE IF NOT EXISTS subscriber_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER,
            email TEXT,
            article_id INTEGER,
            issue_number INTEGER,
            subject TEXT,
            content TEXT,
            sent_at TEXT,
            status TEXT DEFAULT 'sent',
            grade TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    # --- Send integrity + customer truth (Fix-It-All Desks B+D
    # merged, 2026-12-10; Assurance A-1/A-5 + T360-5): provider
    # suppressions, the delivery-event timeline (superset schema:
    # both desks' columns), suppression intents, retention snapshots.
    # Modules of record: send_integrity.py + customer_truth.py.
    'suppressions': '''
        CREATE TABLE IF NOT EXISTS suppressions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            kind TEXT,
            provider_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(email, kind)
        )
    ''',
    'delivery_events': '''
        CREATE TABLE IF NOT EXISTS delivery_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            delivery_log_id INTEGER,
            provider_message_id TEXT,
            email TEXT,
            event_type TEXT,
            event_at TEXT,
            detail TEXT,
            provider TEXT DEFAULT 'resend',
            occurred_at TEXT,
            raw TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'suppression_intents': '''
        CREATE TABLE IF NOT EXISTS suppression_intents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            reason TEXT NOT NULL,
            provider_message_id TEXT,
            source TEXT DEFAULT 'resend_webhook',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            applied INTEGER DEFAULT 0,
            UNIQUE(email, reason)
        )
    ''',
    'retention_snapshots': '''
        CREATE TABLE IF NOT EXISTS retention_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT NOT NULL,
            week_end TEXT,
            refund_pct REAL,
            retained_pct REAL,
            customers INTEGER,
            refunds INTEGER,
            condition TEXT,
            silent_stayers INTEGER,
            digest_line TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(week_start)
        )
    ''',
    # --- Numbering + retention CRM (James's order 2026-12-10 01:06 ET;
    # module of record: customer_crm.py) ---
    'crm_counters': '''
        CREATE TABLE IF NOT EXISTS crm_counters (
            name TEXT PRIMARY KEY,
            value INTEGER NOT NULL DEFAULT 0
        )
    ''',
    'piece_issues': '''
        CREATE TABLE IF NOT EXISTS piece_issues (
            issue_no INTEGER PRIMARY KEY,
            asset_id TEXT,
            subject TEXT,
            released_at TEXT,
            release_channel TEXT DEFAULT 'email',
            recipient_count INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(asset_id)
        )
    ''',
    'customer_cycles': '''
        CREATE TABLE IF NOT EXISTS customer_cycles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER NOT NULL,
            customer_no TEXT,
            cycle_no INTEGER NOT NULL,
            cycle_start TEXT NOT NULL,
            cycle_due TEXT NOT NULL,
            plan TEXT,
            status TEXT DEFAULT 'open',
            closed_at TEXT,
            closing_tx TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(subscriber_id, cycle_no)
        )
    ''',
    'customer_events': '''
        CREATE TABLE IF NOT EXISTS customer_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER,
            customer_no TEXT,
            event_type TEXT NOT NULL,
            ref TEXT,
            amount REAL,
            currency TEXT DEFAULT 'USD',
            note TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    # --- Household rule (James's 360 order 2026-12-10 01:39 ET;
    # module of record: household.py) ---
    'household_counters': '''
        CREATE TABLE IF NOT EXISTS household_counters (
            name TEXT PRIMARY KEY,
            value INTEGER NOT NULL DEFAULT 0
        )
    ''',
    'household_groups': '''
        CREATE TABLE IF NOT EXISTS household_groups (
            household_key TEXT PRIMARY KEY,
            shared_ok INTEGER NOT NULL DEFAULT 0,
            shared_ok_ref TEXT,
            shared_ok_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'household_members': '''
        CREATE TABLE IF NOT EXISTS household_members (
            email TEXT PRIMARY KEY,
            household_key TEXT NOT NULL,
            basis TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    # --- Reviews + referrals intake (James's order 2026-12-10 01:39 ET;
    # module of record: reviews.py). Submissions queue for moderation —
    # nothing displays unmoderated. Referrals hold names + emails ONLY
    # (Square-Collects rule: no card data anywhere). ---
    'customer_reviews': '''
        CREATE TABLE IF NOT EXISTS customer_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_no TEXT,
            subscriber_id INTEGER,
            customer_no TEXT,
            email TEXT,
            display_name TEXT,
            kind TEXT NOT NULL DEFAULT 'review',
            rating INTEGER,
            title TEXT,
            body TEXT NOT NULL,
            issue_ref TEXT,
            transaction_ref TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            moderated_by TEXT,
            moderated_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'referrals': '''
        CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            referrer_subscriber_id INTEGER,
            referrer_customer_no TEXT,
            referrer_name TEXT,
            referrer_email TEXT NOT NULL,
            referred_name TEXT,
            referred_email TEXT NOT NULL,
            note TEXT,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    # --- Owner's Refund Queue + Approve-All (James's rulings
    # 2026-12-07 17:03 ET §R2.2 · 2026-12-10 01:56 ET; module of
    # record: refund_queue.py). Refunds come to James; no AI executes
    # one. Items land 'pending'; only a refund_batches approval
    # record (his Approve-All click) can move one to the rail. ---
    'refund_requests': '''
        CREATE TABLE IF NOT EXISTS refund_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ref_no TEXT UNIQUE,
            subscriber_id INTEGER,
            customer_no TEXT,
            email TEXT,
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'USD',
            reason TEXT,
            ticket_id INTEGER,
            ticket_ref TEXT,
            transaction_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            batch_id INTEGER,
            square_refund_id TEXT,
            error TEXT,
            requested_at TEXT,
            decided_at TEXT,
            executed_at TEXT,
            removed_at TEXT,
            removed_by TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'refund_batches': '''
        CREATE TABLE IF NOT EXISTS refund_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_no TEXT UNIQUE,
            approved_by TEXT NOT NULL,
            approved_at TEXT NOT NULL,
            item_count INTEGER NOT NULL DEFAULT 0,
            total_amount REAL NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'USD',
            execution_mode TEXT NOT NULL DEFAULT 'inert',
            status TEXT NOT NULL DEFAULT 'approved',
            executed_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    # --- Dunning loop + webhook dead-letter log (Fix-It-All Desk A,
    # 2026-12-10; modules of record: dunning.py, webhook_deadletter.py).
    # A failed payment opens one dunning case; the sequence
    # (immediate / day-3 / day-7) is recorded in dunning_sends and
    # escalation to a #SIL-BIL ticket happens only after it exhausts.
    # DUNNING_EXECUTION_ENABLED (default OFF) gates live sends.
    # webhook_events is the received-vs-processed comparison the
    # dead-letter sweep reads. ---
    'dunning_cases': '''
        CREATE TABLE IF NOT EXISTS dunning_cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER,
            email TEXT,
            customer_no TEXT,
            payment_id TEXT,
            event_id TEXT,
            source TEXT NOT NULL DEFAULT 'square',
            state TEXT NOT NULL DEFAULT 'active',
            failed_at TEXT NOT NULL,
            grace_deadline TEXT,
            escalate_at TEXT,
            ticket_id INTEGER,
            ticket_ref TEXT,
            resolved_at TEXT,
            resolution TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT
        )
    ''',
    'dunning_sends': '''
        CREATE TABLE IF NOT EXISTS dunning_sends (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER,
            kind TEXT NOT NULL,
            subscriber_id INTEGER,
            email TEXT,
            subject TEXT,
            body TEXT,
            idempotency_key TEXT,
            mode TEXT NOT NULL DEFAULT 'simulated',
            status TEXT NOT NULL DEFAULT 'simulated',
            scheduled_at TEXT,
            sent_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(case_id, kind)
        )
    ''',
    'webhook_events': '''
        CREATE TABLE IF NOT EXISTS webhook_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            event_id TEXT NOT NULL,
            event_type TEXT,
            received_at TEXT NOT NULL,
            processed_at TEXT,
            process_status TEXT,
            detail TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source, event_id)
        )
    ''',
    # --- Per-issue customer grading (James's order 2026-12-10 01:52 ET;
    # module of record: issue_grading.py). issue_grades SUPERSEDES the
    # legacy issue_ratings above (kept for its history + old tests);
    # customer_preferences is the rolling profile on the retention
    # record, computed from the customer's own grades. ---
    'issue_grades': '''
        CREATE TABLE IF NOT EXISTS issue_grades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER,
            customer_no TEXT,
            email TEXT,
            asset_id TEXT,
            article_id INTEGER,
            issue_no INTEGER,
            delivery_log_id INTEGER,
            liked INTEGER,
            stars INTEGER,
            comment TEXT,
            tags TEXT,
            source TEXT NOT NULL DEFAULT 'email_link',
            piece_words INTEGER,
            piece_photos INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT
        )
    ''',
    'customer_preferences': '''
        CREATE TABLE IF NOT EXISTS customer_preferences (
            subscriber_id INTEGER PRIMARY KEY,
            customer_no TEXT,
            grades_count INTEGER NOT NULL DEFAULT 0,
            avg_stars REAL,
            like_ratio REAL,
            photo_affinity REAL NOT NULL DEFAULT 0,
            length_band TEXT NOT NULL DEFAULT 'standard',
            target_photo_count INTEGER NOT NULL DEFAULT 2,
            tag_counts TEXT,
            comment_themes TEXT,
            updated_at TEXT
        )
    ''',
    'schema_migrations': '''
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT DEFAULT CURRENT_TIMESTAMP,
            description TEXT
        )
    ''',
    # --- Support Mini-Bot (90% auto-handle) ---
    'support_faqs': '''
        CREATE TABLE IF NOT EXISTS support_faqs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tag TEXT UNIQUE,
            category TEXT,
            question TEXT,
            answer TEXT,
            keywords TEXT,
            hits INTEGER DEFAULT 0,
            auto_resolve INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''',
    'support_tickets': '''
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            subject TEXT,
            category TEXT,
            intent TEXT,
            priority TEXT DEFAULT 'normal',
            status TEXT DEFAULT 'open',
            sentiment TEXT,
            auto_resolved INTEGER DEFAULT 0,
            escalated INTEGER DEFAULT 0,
            escalate_reason TEXT,
            session_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            resolved_at TEXT,
            assigned_to TEXT DEFAULT 'bot'
        )
    ''',
    'support_messages': '''
        CREATE TABLE IF NOT EXISTS support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER,
            role TEXT,
            content TEXT,
            via TEXT DEFAULT 'bot',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(ticket_id) REFERENCES support_tickets(id)
        )
    ''',
}

# Columns that may be missing on older databases — applied via ALTER TABLE
_MIGRATION_ALTERS: List[str] = [
    "ALTER TABLE agent_audit ADD COLUMN input_tokens INTEGER DEFAULT 0",
    "ALTER TABLE agent_audit ADD COLUMN output_tokens INTEGER DEFAULT 0",
    "ALTER TABLE agent_audit ADD COLUMN cost REAL DEFAULT 0",
    "ALTER TABLE legal_reviews ADD COLUMN compliance_score REAL DEFAULT 0",
    # Sync fix (2026-12-08): Square linkage IDs + entitlement state on subscribers.
    # Additive only — Square-Collects posture: IDs/status the rule permits, never card data.
    "ALTER TABLE subscribers ADD COLUMN square_customer_id TEXT",
    "ALTER TABLE subscribers ADD COLUMN square_subscription_id TEXT",
    "ALTER TABLE subscribers ADD COLUMN period_ends_at TEXT",
    "ALTER TABLE subscribers ADD COLUMN past_due_since TEXT",
    "ALTER TABLE subscribers ADD COLUMN cancelled_at TEXT",
    "ALTER TABLE subscribers ADD COLUMN cancel_reason TEXT",
    # Fix wave (2026-12-09, scale-sim D1): blueprints/billing.py and
    # blueprints/bridge_rail.py write customer_email + status on every
    # ledger row (insert AND the (transaction_id, status) idempotency
    # select). A DB born from this schema alone 500'd the first signed
    # payment event ("no such column: status"). Additive only.
    "ALTER TABLE revenue_ledger ADD COLUMN customer_email TEXT",
    "ALTER TABLE revenue_ledger ADD COLUMN status TEXT",
    # Numbering + CRM synchrony (2026-12-10, James's order 01:06 ET):
    # the house customer number on the subscriber record, and the cycle
    # a payment fact paid for on the ledger row. Additive only; card
    # data is never a column anywhere (Square-Collects rule).
    "ALTER TABLE subscribers ADD COLUMN customer_no TEXT",
    "ALTER TABLE revenue_ledger ADD COLUMN cycle_no INTEGER",
    # Send integrity A-5 (2026-12-10): the Resend message id on the
    # delivery ledger row — the join key for provider webhook events.
    "ALTER TABLE delivery_logs ADD COLUMN provider_message_id TEXT",
]


def get_connection(path: Optional[str] = None) -> sqlite3.Connection:
    """Return a new sqlite3 connection with WAL mode and row_factory set."""
    db_path = path or DB_PATH
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    # Enable WAL mode for concurrent read/write safety
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    # Busy timeout so concurrent writers don't immediately fail
    try:
        conn.execute("PRAGMA busy_timeout=5000")
    except Exception:
        pass
    return conn


def execute_sql(query: str, params: tuple = (), commit: bool = False, fetch_lastrowid: bool = False, db_path: Optional[str] = None) -> Any:
    """Execute SQL with proper connection handling."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    try:
        cur.execute(query, params)
        statement = (query or '').lstrip().upper()
        if statement.startswith(('SELECT', 'WITH', 'PRAGMA', 'EXPLAIN')):
            return cur.fetchall()
        if commit:
            conn.commit()
        if fetch_lastrowid:
            return cur.lastrowid
        return cur.rowcount
    finally:
        cur.close()
        conn.close()


def fetch_one(query: str, params: tuple = (), db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Fetch a single row as a dict."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    try:
        cur.execute(query, params)
        row = cur.fetchone()
        if row:
            return dict(row)
        return None
    finally:
        cur.close()
        conn.close()


def fetch_all(query: str, params: tuple = (), db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Fetch all rows as a list of dicts."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    try:
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()


def scalar(query: str, params: tuple = (), db_path: Optional[str] = None) -> Any:
    """Fetch a single scalar value."""
    row = fetch_one(query, params, db_path)
    if row:
        return list(row.values())[0]
    return None


def init_schema(path: Optional[str] = None) -> None:
    """Create all canonical tables and apply migration columns. Idempotent."""
    db_path = path or DB_PATH
    conn = get_connection(db_path)
    cur = conn.cursor()
    try:
        # Set schema version
        cur.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')

        # Create all tables
        for name, ddl in CANONICAL_TABLES.items():
            try:
                cur.execute(ddl)
            except Exception as e:
                logger.warning('Table %s creation failed: %s', name, e)

        # Apply migration columns for existing databases
        for alter in _MIGRATION_ALTERS:
            try:
                cur.execute(alter)
            except Exception:
                pass  # Column already exists

        # Record schema version
        cur.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) VALUES (?, ?)",
            (SCHEMA_VERSION, "Unified canonical schema v2")
        )

        conn.commit()
        logger.info("Database schema initialized at %s (version %d)", db_path, SCHEMA_VERSION)
    except Exception as e:
        logger.error("Schema initialization failed: %s", e)
    finally:
        cur.close()
        conn.close()


def get_db_path() -> str:
    """Return the canonical database path."""
    return DB_PATH
