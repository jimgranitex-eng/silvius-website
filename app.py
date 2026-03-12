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

# Load "Fuel" from Render Environment Variables
openai.api_key = os.environ.get("OPENAI_API_KEY")

# Initialize Square Client
from square.environment import SquareEnvironment
square_client = Square(
    token=os.environ.get('SQUARE_ACCESS_TOKEN'),
    environment=SquareEnvironment.SANDBOX
)

# 2. DATABASE SETUP
def init_db():
    conn = sqlite3.connect('empire_customers.db')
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
            conn = sqlite3.connect('empire_customers.db')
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
        
        conn = sqlite3.connect('empire_customers.db')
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
    conn = sqlite3.connect('empire_customers.db')
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM subscribers")
    total_subs = cursor.fetchone()[0]
    conn.close()
    return jsonify({
        "subscribers": total_subs,
        "revenue": total_subs * 9.99,
        "status": "Operational"
    }), 200

if __name__ == '__main__':
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)