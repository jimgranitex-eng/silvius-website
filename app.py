import os
import sqlite3
import datetime
from flask import Flask, request, jsonify
from flask_cors import CORS  # <--- WE ADDED THIS
from square.client import Client
import openai

# 1. INITIALIZE ENGINE
app = Flask(__name__)
CORS(app)  # <--- WE ADDED THIS (Unlocks the security gate)

# Load "Fuel" from Render Environment Variables
openai.api_key = os.environ.get("OPENAI_API_KEY")

# Initialize Square Client
# 'sandbox' is for testing. Change to 'production' when you are ready for real money.
square_client = Client(
    access_token=os.environ.get('SQUARE_ACCESS_TOKEN'),
    environment='sandbox' 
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

# 3. SQUARE WEBHOOK (The "Incoming Mail" for payments)
@app.route('/square-webhook', methods=['POST'])
def square_webhook():
    data = request.json
    
    # Check if this is a successful payment event
    if data and data.get('type') == 'payment.updated':
        payment_data = data['data']['object']['payment']
        
        # Only act if the payment is COMPLETED
        if payment_data['status'] == 'COMPLETED':
            # Note: You'll eventually pass the email via 'note' or metadata in your checkout
            print(f"💰 SUCCESSFUL SQUARE PAYMENT: {payment_data['id']}")
            
            # Record it in our database
            conn = sqlite3.connect('empire_customers.db')
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO subscribers (email, payment_id, join_date)
                VALUES (?, ?, ?)
            ''', ("NewCustomer@example.com", payment_data['id'], str(datetime.date.today())))
            conn.commit()
            conn.close()

    return jsonify({"status": "received"}), 200

# new helper for free trial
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

# 4. DASHBOARD STATS (For your admin.html)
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
    # Render provides a PORT environment variable. We must use it.
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)