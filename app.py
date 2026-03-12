import os
import sqlite3
import datetime
from flask import Flask, request, jsonify
from flask_cors import CORS
from square import Square
import openai

# 1. INITIALIZE ENGINE
app = Flask(__name__)
CORS(app)

# --- THE EDITORIAL MANDATE (The Newsletter Subject) ---
DEFAULT_EDITORIAL_THEME = "Artificial Intelligence & Business Automation"
DATABASE_PATH = "empire_customers.db"

# Load "Fuel" from Render Environment Variables
openai.api_key = os.environ.get("OPENAI_API_KEY")

# Initialize Square Client
from square.environment import SquareEnvironment
square_client = Square(
    token=os.environ.get('SQUARE_ACCESS_TOKEN'),
    environment=SquareEnvironment.SANDBOX
)

# 2. DATABASE SETUP
def get_db_connection():
    return sqlite3.connect(DATABASE_PATH)


def get_editorial_theme():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", ("editorial_theme",))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else DEFAULT_EDITORIAL_THEME


def set_editorial_theme(theme):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        INSERT INTO settings (key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        ''',
        ("editorial_theme", theme),
    )
    conn.commit()
    conn.close()


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            plan TEXT,
            payment_id TEXT,
            join_date TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    ''')
    cursor.execute(
        '''
        INSERT OR IGNORE INTO settings (key, value)
        VALUES (?, ?)
        ''',
        ("editorial_theme", DEFAULT_EDITORIAL_THEME),
    )
    conn.commit()
    conn.close()

# 3. SQUARE WEBHOOK
@app.route('/square-webhook', methods=['POST'])
def square_webhook():
    data = request.json
    if data and data.get('type') == 'payment.updated':
        payment_data = data['data']['object']['payment']
        if payment_data['status'] == 'COMPLETED':
            print(f"💰 SUCCESSFUL SQUARE PAYMENT: {payment_data['id']}")
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO subscribers (email, payment_id, join_date)
                VALUES (?, ?, ?)
            ''', ("NewCustomer@example.com", payment_data['id'], str(datetime.date.today())))
            conn.commit()
            conn.close()
    return jsonify({"status": "received"}), 200

# 4. FREE TRIAL HELPER
@app.route('/start-trial', methods=['POST'])
def start_trial():
    try:
        data = request.json
        email = data.get('email')
        expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM subscribers WHERE email = ?", (email,))
        if cursor.fetchone():
            return jsonify({"error": "You've already used your trial, buddy!"}), 400
            
        cursor.execute('''
            INSERT INTO subscribers (email, plan, join_date)
            VALUES (?, ?, ?)
        ''', (email, f"Free Trial (Expires: {expiry})", str(datetime.date.today())))
        conn.commit()
        conn.close()
        return jsonify({"status": "Success", "message": "Trial activated! Check your inbox."}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 5. DASHBOARD STATS
@app.route('/api/stats', methods=['GET'])
def get_stats():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM subscribers")
    total_subs = cursor.fetchone()[0]
    conn.close()
    return jsonify({
        "subscribers": total_subs,
        "revenue": total_subs * 9.99,
        "status": "Operational"
    }), 200

# 6. EDITORIAL MANDATE CONTROL
@app.route('/api/office/theme', methods=['GET', 'POST'])
def manage_theme():
    if request.method == 'POST':
        payload = request.get_json(silent=True) or {}
        new_theme = (payload.get('theme') or '').strip()
        if new_theme:
            set_editorial_theme(new_theme)
            # Tell the staff about the pivot
            print(f"🚨 CEO mandate: The official newsletter subject is now: '{new_theme}'")
    return jsonify({"theme": get_editorial_theme()})

if __name__ == '__main__':
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)