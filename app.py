def ensure_basic_tables():
    try:
        execute_sql('''
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                plan TEXT,
                join_date TEXT,
                last_engaged TEXT,
                status TEXT,
                topic_preference TEXT,
                verified_at TEXT
            )
        ''', commit=True)
        
        execute_sql('''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_email TEXT,
                subject TEXT,
                status TEXT,
                provider_response TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)
        
        execute_sql('''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)
        logger.info("Successfully ensured basic tables exist.")
    except Exception as e:
        logger.error(f"Failed to ensure basic tables: {e}")
import os
import sqlite3

import datetime
from datetime import datetime as _dt
import threading
import time
import requests
import base64
import random
import re
import feedparser
from urllib.parse import urlparse, quote_plus
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session
from flask_cors import CORS
import logging
from contextlib import contextmanager
import functools

# Configure logging
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')

# Logger and Flask app
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

app = Flask(__name__)
# Session secret for admin login cookie (use a real secret in production)
app.secret_key = os.environ.get('ADMIN_COOKIE_SECRET') or os.environ.get('APP_SECRET') or 'dev-silvius-secret'
# Default office theme if not provided in environment (safe fallback for frontend stubs)
# Default office theme if not provided in environment (safe fallback for frontend stubs)
OFFICE_THEME = os.environ.get('OFFICE_THEME', 'General Market Radar')
CURRENT_ENGINE_VERSION = "XNS_v1.0.3a | Experimental Canvas"
# Configure CORS: by default do NOT enable wide-open CORS. Set CORS_ORIGINS env to a comma-separated
# list of allowed origins to enable cross-origin requests for API paths.
cors_env = os.environ.get('CORS_ORIGINS', '').strip()
if cors_env:
    try:
        _origins = [o.strip() for o in cors_env.split(',') if o.strip()]
    except Exception:
        _origins = cors_env
    # Only enable CORS for API routes when explicitly configured
    CORS(app, resources={r"/api/*": {"origins": _origins}}, supports_credentials=True)
else:
    # No CORS origins specified — keep same-origin only.
    pass

# Harden session cookie settings. In production enforce secure cookies; in
# development we at least enable HttpOnly and SameSite to reduce CSRF exposure.
try:
    if os.environ.get('FLASK_ENV', '').lower() == 'production':
        app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
    else:
        # Development: avoid forcing Secure (non-HTTPS) cookies, but enable HttpOnly and SameSite.
        app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
except Exception:
    # Don't blow up startup for obscure platforms — best-effort only.
    pass


# === CRITICAL: RESTORE SQLITE HELPERS ===
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def execute_sql(query, params=(), commit=False):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        if commit:
            conn.commit()
        return cursor.lastrowid

def fetch_one(query, params=()):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        row = cursor.fetchone()
        return dict(row) if row else None

# Fail-fast in production if admin API key is not configured. This avoids
# running with an accidental dev fallback in sensitive environments.
try:
    if os.environ.get('FLASK_ENV', '').lower() == 'production' and not (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY')):
        raise RuntimeError('ADMIN_API_KEY must be set in the environment when FLASK_ENV=production')
except Exception:
    # If running in development or non-standard envs, do not abort startup here.
    if os.environ.get('FLASK_ENV', '').lower() == 'production':
        raise

