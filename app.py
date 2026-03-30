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
from contextlib import contextmanager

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

# ========================== DATABASE SETUP ==========================
# Use a bulletproof per-request sqlite3 connection to avoid file-locking
# and stale connection issues when Render (or similar hosts) spins down.
DATABASE_URL = os.environ.get("DATABASE_URL", "empire_data.db")
# Normalize sqlite URL formats like sqlite:///path
if DATABASE_URL.startswith("sqlite:///"):
    DATABASE_URL = DATABASE_URL.replace("sqlite:///", "")

@contextmanager
def get_db_connection():
    conn = sqlite3.connect(DATABASE_URL, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass

def execute_sql(query, params=(), commit=False, fetchone=False):
    """Execute raw SQL using a short-lived sqlite3 connection.
    Returns list of sqlite3.Row objects (indexable and dict-like) unless commit=True,
    in which case returns the lastrowid.
    """
    with get_db_connection() as conn:
        cur = conn.execute(query, params)
        if commit:
            conn.commit()
            return cur.lastrowid
        rows = cur.fetchall()
        if fetchone:
            return rows[0] if rows else None
        return rows

def execute_scalar(query, params=()):
    rows = execute_sql(query, params)
    if not rows:
        return 0
    first = rows[0]
    return first[0]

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
    print("Initializing Bulletproof DB Engine...")
    with get_db_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            plan TEXT,
            payment_id TEXT,
            join_date TEXT,
            last_engaged TEXT DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'active'
        )''')

        conn.execute('''CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            is_used INTEGER DEFAULT 0,
            created_at TEXT
        )''')

        conn.execute('''CREATE TABLE IF NOT EXISTS delivery_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_email TEXT,
            subject TEXT,
            status TEXT,
            provider_response TEXT,
            created_at TEXT
        )''')
        conn.commit()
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
    count = execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,))

    if count < 1:
        print(f"Executing Big Hunt for {topic}. Generating batch...")
        article_batch = generate_article_batch(topic)

        for content in article_batch:
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, ?)",
                (topic, content, str(datetime.date.today())),
                commit=True,
            )
        print(f"Tank filled with {len(article_batch)} premium issues for {topic}.")

# ========================== DELIVERY AGENT ==========================
def delivery_agent_send(target_email, subject, html_content):
    if not RESEND_API_KEY:
        print(f"⚠️ SIMULATED SEND to {target_email}: {subject}")
        return True
    try:
        from_address = "Silvius Intelligence <briefings@silvius.world>"
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
            json={"from": from_address, "to": [target_email], "subject": subject, "html": html_content, "reply_to": "support@silvius.world"}
        )
        if response.status_code == 200:
            return True
        print(f"Delivery Failed: {response.text}")
        return False
    except Exception as e:
        print(f"System Error: {str(e)}")
        return False


def mark_last_update(sender: str, message: str):
    LAST_UPDATE["timestamp"] = datetime.datetime.utcnow().isoformat()
    LAST_UPDATE["sender"] = sender
    LAST_UPDATE["message"] = message

# ========================== ROUTES ==========================
@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/command-center')
@require_admin_key
def command_center():
    return send_from_directory('templates', 'admin.html')

@app.route('/assets/<path:path>')
def serve_assets(path):
    return send_from_directory('assets', path)

@app.route('/api/stats', methods=['GET'])
def get_stats():
    try:
        total_subs = int(execute_scalar("SELECT COUNT(*) FROM subscribers") or 0)
        unused = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        return jsonify({"subscribers": total_subs, "revenue": round(total_subs * 9.99, 2), "status": "Operational", "unused_articles": unused}), 200
    except Exception:
        return jsonify({"subscribers": 0, "revenue": 0.00, "status": "Offline", "unused_articles": 0}), 200

@app.route('/api/health', methods=['GET'])
def api_health():
    try:
        _ = execute_scalar("SELECT 1")
        return jsonify({"ok": True, "version": "local", "db": "ok"}), 200
    except Exception as e:
        return jsonify({"ok": False, "version": "local", "db": f"error: {str(e)}"}), 500
@app.route('/api/admin/purge-tank', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_purge_tank():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    try:
        execute_sql("DELETE FROM content_reservoir", commit=True)
        return jsonify({'status': 'success', 'message': 'Tank purged successfully.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/system-status', methods=['GET'])
def system_status():
    try:
        count = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        return jsonify({"status": "ok", "unused_articles": int(count)}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/system-status', methods=['GET'])
@require_admin_key
def admin_system_status_alias():
    """Compatibility alias for admin dashboard calls."""
    try:
        count = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        return jsonify({
            "master_status": "active",
            "division_6": "active",
            "division_2": "active",
            "factory": "enabled",
            "engine_state": "ONLINE",
            "unused_articles": int(count),
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500
@app.route('/api/admin/run-cloud-scout', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_run_cloud_scout():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    try:
        data = request.get_json(silent=True) or {}
        topic = data.get('topic', 'General Market Radar')
        seed_reservoir_if_empty(topic)
        mark_last_update("CLOUD_SCOUT", f"Reservoir refilled for {topic}")
        return jsonify({'status': 'success', 'message': f'Reservoir Force-Filled for {topic}.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/force-fill-reservoir', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_force_fill_reservoir():
    """Compatibility endpoint expected by admin dashboard JS."""
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    return admin_run_cloud_scout()
@app.route('/api/admin/seed-status', methods=['GET', 'OPTIONS'])
@require_admin_key
def admin_seed_status():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    try:
        count = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        return jsonify({'status': 'ok', 'unused_articles': int(count)}), 200
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/pump-water-tower', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_pump_water_tower():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    payload = request.get_json(silent=True) or {}
    topic = payload.get('topic', 'General Intelligence')
    try:
        count = int(payload.get('count', 3))
    except Exception:
        count = 3

    inserted = 0
    try:
        articles = []
        while len(articles) < count:
            batch = generate_article_batch(topic)
            for a in batch:
                articles.append(a)
                if len(articles) >= count:
                    break

<<<<<<< HEAD
        for art in articles:
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, ?)",
                (topic, art, str(datetime.date.today())),
                commit=True,
            )
            inserted += 1

        mark_last_update("WATER_TOWER", f"Inserted {inserted} items for {topic}")
=======
        with engine.begin() as conn:
            for art in articles:
                conn.execute(text("""
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at)
                    VALUES (:t, :c, 0, :d)
                """), {"t": topic, "c": art, "d": str(datetime.date.today())})
                inserted += 1
>>>>>>> c41cc6a (024)

        return jsonify({'status': 'success', 'inserted': inserted}), 200
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500

<<<<<<< HEAD

@app.route('/api/admin/force-trial-dump', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_force_trial_dump():
    """Minimal safe manual ignition endpoint for dashboard compatibility."""
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    payload = request.get_json(silent=True) or {}
    target_email = payload.get('target_email', 'uubjin@gmail.com')
    topic = payload.get('topic', 'General Market Radar')
    requested = payload.get('count', 3)
    try:
        count = max(1, int(requested))
    except Exception:
        count = 3

    sent = 0
    errors = []
    for _ in range(count):
        try:
            seed_reservoir_if_empty(topic)
            row = execute_sql("SELECT id FROM content_reservoir WHERE is_used = 0 AND niche_topic = ? LIMIT 1", (topic,), fetchone=True)
            if not row:
                continue
            article_id = row[0]
            execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)

            token = base64.urlsafe_b64encode(f"{target_email}|{article_id}".encode('utf-8')).decode('utf-8')
            html = f"<p>Issue #{article_id} ready for {topic}.</p><p><a href='https://silvius-website.onrender.com/api/unlock-edition?token={token}'>Unlock</a></p>"
            delivery_agent_send(target_email, f"Issue #{article_id} is ready", html)
            sent += 1
        except Exception as e:
            errors.append(str(e))

    mark_last_update("MANUAL_IGNITION", f"Dispatched {sent}/{count} trial dumps")

    return jsonify({"status": "success", "requested": count, "dispatched": sent, "errors": errors[:3]}), 200


@app.route('/api/admin/debug-config', methods=['GET'])
@require_admin_key
def admin_debug_config():
    return jsonify({
        "ok": True,
        "has_admin_key_env": bool(os.environ.get('ADMIN_API_KEY')),
        "has_resend_key": bool(RESEND_API_KEY),
        "has_gemini_key": bool(GEMINI_KEY),
    }), 200


@app.route('/api/admin/delivery-status', methods=['GET'])
@require_admin_key
def admin_delivery_status():
    return jsonify({"ok": bool(RESEND_API_KEY), "provider": "resend" if RESEND_API_KEY else "simulated"}), 200


@app.route('/api/admin/run-diagnostics', methods=['GET'])
@require_admin_key
def admin_run_diagnostics():
    try:
        subscribers_count = int(execute_scalar("SELECT COUNT(*) FROM subscribers") or 0)
        reservoir_count = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir") or 0)
        return jsonify({"db_ok": True, "subscribers_count": int(subscribers_count), "reservoir_count": int(reservoir_count)}), 200
    except Exception as e:
        return jsonify({"db_ok": False, "error": str(e)}), 500


@app.route('/api/admin/executive-audit', methods=['GET'])
@require_admin_key
def admin_executive_audit():
    try:
        total_subs = int(execute_scalar("SELECT COUNT(*) FROM subscribers") or 0)
        unused = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        score = 80 if unused > 0 else 65
        grade = 'A' if score >= 90 else ('B' if score >= 80 else 'C')
        summary = f"System stable. Subscribers: {total_subs}. Unused issues: {unused}."
        return jsonify({"score": score, "system_grade": grade, "executive_summary": summary}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/admin/stats', methods=['GET'])
@require_admin_key
def admin_stats_alias():
    return get_stats()


@app.route('/api/admin/engine/status', methods=['GET'])
@require_admin_key
def admin_engine_status():
    return jsonify({"engine_state": ENGINE_STATE}), 200


@app.route('/api/admin/engine/toggle', methods=['POST'])
@require_admin_key
def admin_engine_toggle():
    global ENGINE_STATE
    ENGINE_STATE = "OFFLINE" if ENGINE_STATE == "ONLINE" else "ONLINE"
    mark_last_update("ENGINE", f"Engine switched to {ENGINE_STATE}")
    return jsonify({"engine_state": ENGINE_STATE}), 200


@app.route('/api/cron/trigger', methods=['POST'])
@require_admin_key
def api_cron_trigger():
    topic = (request.get_json(silent=True) or {}).get('topic', 'General Market Radar')
    seed_reservoir_if_empty(topic)
    mark_last_update("CRON", f"Cycle triggered for {topic}")
    return jsonify({"status": f"Cycle completed for {topic}"}), 200


@app.route('/api/admin/tank-telemetry', methods=['GET'])
@require_admin_key
def admin_tank_telemetry():
    unused = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    used = int(execute_scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 1") or 0)
    total = int(unused + used)
    ceiling = max(50, total if total > 0 else 50)
    pct = (unused / ceiling) * 100 if ceiling else 0
    return jsonify({
        "unused_inventory": int(unused),
        "used_inventory": int(used),
        "total_inventory": int(total),
        "dynamic_ceiling": int(ceiling),
        "tank_percentage": float(round(pct, 2)),
        "daily_burn_rate": 1,
        "days_remaining": float(round(unused / 1, 2)) if unused else 0.0,
    }), 200


@app.route('/api/admin/last-update', methods=['GET'])
@require_admin_key
def admin_last_update():
    return jsonify({"ok": True, **LAST_UPDATE}), 200


@app.route('/api/admin/live-stats', methods=['GET'])
@require_admin_key
def admin_live_stats():
    active = int(execute_scalar("SELECT COUNT(*) FROM subscribers WHERE status = 'active'") or 0)
    trial = int(execute_scalar("SELECT COUNT(*) FROM subscribers WHERE plan = 'Free Trial'") or 0)
    paid = int(execute_scalar("SELECT COUNT(*) FROM subscribers WHERE plan != 'Free Trial'") or 0)
    return jsonify({"active": int(active), "trial": int(trial), "paid": int(paid), "revenue": float(paid) * 9.99}), 200


@app.route('/api/admin/last-emails', methods=['GET'])
@require_admin_key
def admin_last_emails():
    n = request.args.get('n', 20)
    try:
        limit = max(1, min(200, int(n)))
    except Exception:
        try:
            count = int(payload.get('count', 3))
        except Exception:
            count = 3

        inserted = 0
        try:
            articles = []
            while len(articles) < count:
                batch = generate_article_batch(topic)
                for a in batch:
                    articles.append(a)
                    if len(articles) >= count:
                        break

            for art in articles:
                execute_sql(
                    "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, ?)",
                    (topic, art, str(datetime.date.today())),
                    commit=True,
                )
                inserted += 1

            mark_last_update("WATER_TOWER", f"Inserted {inserted} items for {topic}")

            return jsonify({'status': 'success', 'inserted': inserted}), 200
        except Exception as e:
            return jsonify({'status': 'error', 'error': str(e)}), 500
    today = str(datetime.date.today())
    rows = execute_sql("SELECT id, email, plan, join_date, status FROM subscribers WHERE join_date = ? ORDER BY id DESC", (today,))
    return jsonify([{"id": r[0], "email": r[1], "plan": r[2], "join_date": r[3], "status": r[4]} for r in rows]), 200


@app.route('/api/subscribers/<int:subscriber_id>', methods=['DELETE'])
@require_admin_key
def delete_subscriber_by_id(subscriber_id):
    execute_sql("DELETE FROM subscribers WHERE id = ?", (subscriber_id,), commit=True)
    mark_last_update("SUBSCRIBERS", f"Deleted subscriber id={subscriber_id}")
    return jsonify({"status": "ok", "deleted_id": subscriber_id}), 200


@app.route('/api/admin/subscriber/delete', methods=['POST'])
@require_admin_key
def admin_subscriber_delete():
    data = request.get_json(silent=True) or {}
    email = data.get('email')
    if not email:
        return jsonify({"error": "email required"}), 400
    execute_sql("DELETE FROM subscribers WHERE email = ?", (email,), commit=True)
    mark_last_update("SUBSCRIBERS", f"Deleted subscriber email={email}")
    return jsonify({"status": "ok", "deleted_email": email}), 200


@app.route('/api/office/test-fire', methods=['POST'])
@require_admin_key
def office_test_fire():
    data = request.get_json(silent=True) or {}
    emails = data.get('emails', []) or []
    subject = data.get('subject', 'Silvius Test')
    content = data.get('content', 'Diagnostics test.')
    sent = 0
    for e in emails:
        if delivery_agent_send(e, subject, f"<p>{content}</p>"):
            sent += 1
    mark_last_update("OFFICE", f"Test fire sent {sent}/{len(emails)}")
    return jsonify({"ok": True, "sent": sent, "requested": len(emails)}), 200

=======
>>>>>>> c41cc6a (024)
@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    data = request.get_json() or {}
    email = data.get('email')
    topic = data.get('topic', 'General Market Radar')
    
    if not email:
        return jsonify({'error': 'Email required'}), 400

    try:
        execute_sql(
            """INSERT INTO subscribers (email, plan, join_date, last_engaged) 
               VALUES (?, 'Free Trial', ?, CURRENT_TIMESTAMP)
               ON CONFLICT(email) DO UPDATE SET last_engaged = CURRENT_TIMESTAMP""",
            (email, str(datetime.date.today())),
            commit=True,
        )

        seed_reservoir_if_empty(topic)

        row = execute_sql("SELECT id FROM content_reservoir WHERE is_used = 0 AND niche_topic = ? LIMIT 1", (topic,), fetchone=True)
        if not row:
            return jsonify({'error': 'Tank empty.'}), 400
        article_id = row[0]
        execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)

        secure_token = base64.urlsafe_b64encode(f"{email}|{article_id}".encode('utf-8')).decode('utf-8')
        
        final_html = f'''
        <div style="background-color: #0f172a; padding: 50px 20px; text-align: center; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #1e293b; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);">
                <div style="background-color: #10b981; padding: 20px;">
                    <h1 style="color: #ffffff; margin: 0; font-size: 24px; letter-spacing: 1px;">SILVIUS EMPIRE</h1>
                </div>
                <div style="padding: 40px 30px;">
                    <h2 style="color: #f8fafc; margin-top: 0;">Issue #{article_id} is Ready</h2>
                    <p style="color: #94a3b8; font-size: 16px; line-height: 1.6;">Your latest encrypted intelligence briefing on <strong>{topic}</strong> has been successfully compiled.</p>
                    <a href="https://silvius-website.onrender.com/api/unlock-edition?token={secure_token}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: bold; font-size: 16px; margin-top: 25px; text-transform: uppercase; letter-spacing: 0.5px;">Unlock My Edition</a>
                </div>
            </div>
        </div>
        '''
        
        delivery_agent_send(email, f"Action Required: Issue #{article_id} is ready", final_html)
        return jsonify({'status': 'success', 'message': 'Trial activated! Check inbox.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/unlock-edition', methods=['GET'])
def unlock_edition():
    token = request.args.get('token')
    if not token:
        return "Invalid Security Token", 403
        
    try:
        decoded = base64.urlsafe_b64decode(token.encode('utf-8')).decode('utf-8')
        email, article_id = decoded.split('|')
        
        execute_sql("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = ?", (email,), commit=True)
        current_article = execute_sql("SELECT finished_newsletter, created_at, niche_topic FROM content_reservoir WHERE id = ?", (article_id,), fetchone=True)

        if current_article:
            topic = current_article[2]
            archive_rows = execute_sql("SELECT id, created_at FROM content_reservoir WHERE niche_topic = ? ORDER BY id DESC LIMIT 5", (topic,))
        else:
            archive_rows = []
            
        if current_article:
            article_content, raw_date, article_topic = current_article
            # Format Main Article Date to 'Month DD, YYYY'
            try:
                if raw_date:
                    dt_obj = _dt.strptime(str(raw_date)[:10], "%Y-%m-%d")
                    display_date = dt_obj.strftime("%B %d, %Y")
                else:
                    display_date = _dt.now().strftime("%B %d, %Y")
            except Exception:
                display_date = str(raw_date)[:10]

            # Build Archive Links dynamically with formatted dates
            archive_html = ""
            for row in archive_rows:
                a_id, a_date = row
                try:
                    if a_date:
                        a_dt_obj = _dt.strptime(str(a_date)[:10], "%Y-%m-%d")
                        d_date = a_dt_obj.strftime("%B %d, %Y")
                    else:
                        d_date = "Recent"
                except Exception:
                    d_date = str(a_date)[:10]
                archive_html += f'<li style="margin-bottom: 12px;"><a href="#" style="color: #3b82f6; text-decoration: none; font-size: 0.95rem;">Issue #{a_id} — {d_date}</a></li>'

            premium_portal_html = f'''
            <!DOCTYPE html>
            <html lang="en">
            <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <title>Silvius VIP Dashboard</title>
                <style>
                    body {{ background-color: #0f172a; color: #e2e8f0; font-family: 'Segoe UI', system-ui, sans-serif; margin: 0; padding: 0; display: flex; height: 100vh; overflow: hidden; }}
                    /* Sidebar */
                    .sidebar {{ width: 250px; background-color: #1e293b; border-right: 1px solid #334155; padding: 20px; display: flex; flex-direction: column; }}
                    .brand {{ font-weight: bold; color: #10b981; font-size: 1.2rem; margin-bottom: 30px; letter-spacing: 1px; }}
                    .profile-card {{ background: #0f172a; padding: 15px; border-radius: 8px; margin-bottom: 30px; border: 1px solid #334155; }}
                    .archive-list {{ list-style: none; padding: 0; overflow-y: auto; flex-grow: 1; }}
                    /* Main Content */
                    .main-content {{ flex-grow: 1; padding: 40px; overflow-y: auto; background-color: #0f172a; }}
                    .article-container {{ max-width: 800px; margin: 0 auto; background-color: #1e293b; padding: 40px; border-radius: 12px; box-shadow: 0 10px 15px -3px rgba(0,0,0,0.5); }}
                    .meta-bar {{ color: #94a3b8; font-size: 0.9rem; margin-bottom: 30px; border-bottom: 1px solid #334155; padding-bottom: 15px; display: flex; justify-content: space-between; }}
                    .article-content h2 {{ color: #f8fafc; border-bottom: 2px solid #3b82f6; padding-bottom: 10px; margin-top: 30px; }}
                    .article-content p, .article-content li {{ font-size: 1.1rem; line-height: 1.7; color: #cbd5e1; }}
                    .btn {{ padding: 10px 20px; border-radius: 6px; text-decoration: none; font-weight: bold; display: inline-block; margin-top: 20px; }}
                    .btn-danger {{ border: 1px solid #ef4444; color: #ef4444; }}
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <div class="brand">SILVIUS EMPIRE</div>
                    <div class="profile-card">
                        <div style="font-size: 0.8rem; color: #94a3b8;">VIP MEMBER</div>
                        <div style="font-weight: bold; font-size: 0.9rem; word-wrap: break-word;">{email}</div>
                        <div style="margin-top: 10px; font-size: 0.8rem; color: #10b981;">Status: Active</div>
                    </div>
                    <h3 style="font-size: 1rem; color: #64748b; border-bottom: 1px solid #334155; padding-bottom: 5px;">THE ARCHIVE</h3>
                    <ul class="archive-list">
                        {archive_html}
                    </ul>
                </div>
                
                <div class="main-content">
                    <div class="article-container">
                        <div class="meta-bar">
                            <span><strong>ISSUE #{article_id}</strong> | {article_topic}</span>
                            <span>DECRYPTED: {display_date}</span>
                        </div>
                        <div class="article-content">
                            {article_content}
                        </div>
                        <div style="margin-top: 40px; padding-top: 20px; border-top: 1px solid #334155;">
                            <a href="#" class="btn btn-danger">Cancel Auto-Bill</a>
                        </div>
                    </div>
                </div>
            </body>
            </html>
            '''
            return premium_portal_html
        return "Article secured or not found.", 404
    except Exception as e:
        return "Token Decryption Failed.", 403

# ========================== STARTUP ==========================
<<<<<<< HEAD
# Run DB initialization but don't raise on import-time failures —
# keep startup resilient for environments where DB access may be
# temporarily unavailable (tests / CI). Errors are logged but
# won't prevent the module from importing.
try:
    init_db()
except Exception as e:
    # Log non-fatal initialization error; keep the app importable.
    print(f"⚠️ init_db() failed (non-fatal): {e}")
=======
init_db()

>>>>>>> c41cc6a (024)
