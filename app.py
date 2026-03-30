import os
import sqlite3
import datetime
from datetime import datetime as _dt
import threading
import time
import requests
import base64
import random
from flask import Flask, request, jsonify, make_response, send_from_directory
from flask_cors import CORS
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

# ========================== FLASK APP ==========================
app = Flask(__name__, static_folder='assets')
CORS(app)

# ========================== AI & DELIVERY CONFIG ==========================
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")
ENGINE_STATE = "ONLINE"
LAST_UPDATE = {
    "timestamp": datetime.datetime.utcnow().isoformat(),
    "sender": "SYSTEM",
    "message": "Bootstrap complete",
}

# ========================== DATABASE ENGINE ==========================
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///empire_data.db")

# Robust engine selection to avoid 'closed database' errors on platforms
# that sleep (Render Free Tier). Use NullPool for SQLite to ensure a fresh
# connection is created for every usage instead of reusing a stale connection.
if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
        future=True,
    )
else:
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=300,
        future=True,
    )

# ========================== SECURITY DECORATOR ==========================
from functools import wraps
def require_admin_key(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        admin_key = os.environ.get('ADMIN_API_KEY')
        if not admin_key:
            return jsonify({'error': 'Server misconfigured: ADMIN_API_KEY is not set', 'status': 500}), 500
        req_key = request.args.get('key') or request.headers.get('X-Admin-Key')
        if req_key != admin_key:
            return jsonify({'error': 'Unauthorized', 'status': 403}), 403
        return f(*args, **kwargs)
    return wrapper

# ========================== DATABASE INITIALIZATION ==========================
def init_db():
    with engine.begin() as conn:
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                plan TEXT,
                payment_id TEXT,
                join_date TEXT,
                last_engaged TEXT DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'active'
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_email TEXT,
                subject TEXT,
                status TEXT,
                provider_response TEXT,
                created_at TEXT
            )
        '''))
    seed_reservoir_if_empty()

# ========================== GEMINI AI ENGINE ==========================
def generate_article_batch(topic):
    """Context-aware Local Generator: uses niche templates for more realistic output."""
    try:
        print(f"⚙️ Engaging Context-Aware Local Generator for: {topic}")
        articles = []
        topic_lower = (topic or '').lower()

        # Culinary / Food Niche
        if any(word in topic_lower for word in ['food', 'kitchen', 'cooking', 'restaurant', 'dining']):
            exec_sum = f"The {topic} sector is experiencing a culinary renaissance. Supply chain optimizations and shifting consumer palates are creating high-margin opportunities for those who know where to source."
            deep_dive = f"Beyond the immediate consumer trends, the backend of the {topic} industry is being quietly revolutionized. From automated prep-lines to hyper-local sourcing, operational friction is vanishing. Margins that were traditionally razor-thin are expanding for operators who leverage these new logistical networks."
            action = ["Audit local supplier networks for sourcing inefficiencies.", "Implement dynamic pricing based on seasonal ingredient availability.", "Target high-yield culinary niches over broad, generic menus."]
            quote = f"The modern {topic} operation lives and dies by its supply chain, not just its recipes."

        # Fashion / Retail Niche
        elif any(word in topic_lower for word in ['fashion', 'apparel', 'clothing', 'retail', 'style']):
            exec_sum = f"The {topic} market is no longer just about aesthetics; it is a highly volatile asset class. Material scarcity and rapid trend-cycles are punishing legacy brands while rewarding agile creators."
            deep_dive = f"The true leverage in {topic} lies in localized manufacturing and predictive inventory. Brands that depend on 6-month overseas lead times are bleeding capital. The new winners are utilizing micro-factories and algorithmic demand forecasting to drop collections with near-zero dead stock."
            action = ["Shift 20% of inventory budget to rapid-prototyping.", "Liquidate seasonal dead-stock immediately to free up capital.", "Establish relationships with near-shore micro-manufacturers."]
            quote = f"Agility in the {topic} space is no longer a luxury; it is the sole prerequisite for survival."

        # Real Estate / Housing Niche
        elif any(word in topic_lower for word in ['real estate', 'home', 'housing', 'renovation', 'property']):
            exec_sum = f"The landscape of {topic} is decoupling from traditional interest-rate dependencies. A hidden stratum of cash-rich buyers and institutional accumulators are rewriting the valuation models."
            deep_dive = f"While retail buyers in the {topic} sector are frozen by macroeconomic fears, smart money is executing surgical acquisitions. The data indicates a massive shift toward multi-use zoning and distressed asset rehabilitation. The properties that require the most vision are currently offering the deepest discounts."
            action = ["Identify off-market distressed assets in secondary zip codes.", "Calculate rehabilitation ROI before factoring in organic appreciation.", "Liquidate over-leveraged Class B properties immediately."]
            quote = f"In {topic}, the profits are made during the acquisition, not the sale."

        # Default / General Business Niche
        else:
            exec_sum = f"The landscape of {topic} is undergoing a massive structural shift. As legacy institutions struggle to adapt, early operators are positioning themselves for unprecedented leverage."
            deep_dive = f"Historically, the barrier to entry in {topic} has been capital intensity. However, our network has detected a critical divergence. Asset velocity is replacing asset hoarding. The organizations winning in this space are those operating with decentralized, highly-adaptable models."
            action = [f"Re-allocate 15% of capital into emerging {topic} channels.", "Establish alerts for volume drops exceeding 10%.", "Prepare liquidity for upcoming consolidation phases."]
            quote = f"The defining characteristic of this {topic} cycle is not volume, but velocity."

        # Generate the 5 articles using selected niche context
        for i in range(1, 6):
            html_content = f'''
            <div class="article-section">
                <h2 style="color: #f8fafc; font-size: 1.8rem; margin-bottom: 15px;">Executive Summary</h2>
                <p style="font-size: 1.1rem; line-height: 1.7; color: #cbd5e1;">{exec_sum}</p>
            </div>

            <div class="article-section" style="margin-top: 40px;">
                <h2 style="color: #f8fafc; font-size: 1.8rem; margin-bottom: 15px;">The Deep Dive</h2>
                <p style="font-size: 1.1rem; line-height: 1.7; color: #cbd5e1;">{deep_dive}</p>
                <blockquote style="border-left: 4px solid #10b981; padding-left: 15px; margin: 20px 0; font-style: italic; color: #94a3b8;">"{quote}" - Silvius Intelligence</blockquote>
            </div>

            <div class="article-section" style="margin-top: 40px; background-color: #0f172a; padding: 25px; border-radius: 8px; border-left: 4px solid #3b82f6;">
                <h2 style="color: #3b82f6; font-size: 1.5rem; margin-top: 0;">Actionable Intelligence</h2>
                <ul style="font-size: 1.1rem; line-height: 1.7; color: #cbd5e1; padding-left: 20px;">
                    <li style="margin-bottom: 10px;"><strong>Phase 1:</strong> {action[0]}</li>
                    <li style="margin-bottom: 10px;"><strong>Phase 2:</strong> {action[1]}</li>
                    <li style="margin-bottom: 10px;"><strong>Phase 3:</strong> {action[2]}</li>
                </ul>
            </div>
            '''
            articles.append(html_content)

        return articles
    except Exception as e:
        print(f"⚠️ Context-Aware Generator Error: {e}")
        return [f"<h2>Fallback Issue: {topic}</h2><p>Local generator failed.</p>"] * 5

def seed_reservoir_if_empty(topic="General Intelligence"):
    with engine.begin() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = :t AND is_used = 0"), {"t": topic}).scalar()
        
        if count < 1: 
            print(f"Executing Big Hunt for {topic}. Generating local context-aware batch...")
            article_batch = generate_article_batch(topic)
            
            for content in article_batch:
                conn.execute(text("""
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) 
                    VALUES (:t, :c, 0, :d)
                """), {"t": topic, "c": content, "d": str(datetime.date.today())})
            print(f"Tank filled with {len(article_batch)} premium issues for {topic}.")

# ========================== DELIVERY AGENT ==========================
...