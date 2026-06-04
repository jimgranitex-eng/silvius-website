CREATE TABLE content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            raw_newsletter TEXT,
            is_used INTEGER DEFAULT 0,
            sanitized_at TEXT,
            created_at TEXT
        );
