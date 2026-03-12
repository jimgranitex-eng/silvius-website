from flask import Flask, request, jsonify, redirect
import stripe
import openai
import sqlite3
import datetime

# 1. INITIALIZE THE ENGINE
app = Flask(__name__)

# Replace these with your actual secret keys later!
stripe.api_key = "sk_live_your_stripe_key_here"
openai.api_key = "sk_your_openai_key_here"

# 2. THE DATABASE (The Filing Cabinet)
def init_db():
    conn = sqlite3.connect('empire_customers.db')
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            niche TEXT,
            language TEXT,
            payment_status TEXT,
            join_date TEXT
        )
    ''')
    conn.commit()
    conn.close()

# 3. CHECKOUT HELPER (called by the storefront)
@app.route('/create-checkout-session', methods=['POST'])
def create_checkout_session():
    data = request.json or {}
    email = data.get('email')
    if not email:
        return jsonify({'error': 'Email required.'}), 400

    try:
        session = stripe.checkout.Session.create(
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': 'usd',
                    'product_data': {
                        'name': 'Newsletter Empire Subscription',
                        'description': 'Daily AI-generated newsletter'
                    },
                    'unit_amount': 999  # $9.99 per month subscription (for demonstration)
                },
                'quantity': 1,
            }],
            mode='payment',
            success_url=BACKEND_BASE_URL + '/success?session_id={CHECKOUT_SESSION_ID}',
            cancel_url=BACKEND_BASE_URL + '/cancel',
            customer_email=email
        )
        return jsonify({'id': session.id})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# 4. THE CASHIER (Stripe Webhook)
@app.route('/stripe-webhook', methods=['POST'])
def stripe_webhook():
    payload = request.get_data(as_text=True)
    sig_header = request.headers.get('Stripe-Signature')

    try:
        # Verify the payment is real and actually from Stripe
        event = stripe.Webhook.construct_event(
            payload, sig_header, "whsec_your_webhook_secret_here"
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    # If the payment was successful, add the customer to our database!
    if event['type'] == 'checkout.session.completed':
        customer_email = event['data']['object']['customer_details']['email']
        conn = sqlite3.connect('empire_customers.db')
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO subscribers (email, niche, language, payment_status, join_date)
            VALUES (?, ?, ?, ?, ?)
        ''', (customer_email, "General", "English", "Paid", str(datetime.date.today())))
        conn.commit()
        conn.close()
        print(f"🎉 NEW SUBSCRIBER SAVED: {customer_email}")

    return jsonify({"status": "success"}), 200

# 5. THE CONTENT AGENT (OpenAI Generator)
@app.route('/generate-daily-newsletter', methods=['POST'])
def generate_newsletter():
    # In reality, a daily timer (cron job) would trigger this automatically
    try:
        # Ask ChatGPT to write the content
        response = openai.ChatCompletion.create(
            model="gpt-4",
            messages=[
                {"role": "system", "content": "You are a helpful assistant writing a newsletter for seniors."},
                {"role": "user", "content": "Write a short, uplifting 3-paragraph daily newsletter about retirement health."}
            ]
        )
        newsletter_content = response['choices'][0]['message']['content']
        print("📝 NEWSLETTER GENERATED SUCCESSFULLY!")
        return jsonify({"status": "success", "content": newsletter_content}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 6. DASHBOARD FEEDER (Sending real data to admin.html)
@app.route('/api/dashboard-stats', methods=['GET'])
def get_stats():
    conn = sqlite3.connect('empire_customers.db')
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM subscribers")
    total_subs = cursor.fetchone()[0]
    conn.close()
    return jsonify({
        "real_subscribers": total_subs,
        "monthly_revenue": total_subs * 9.99,
        "system_status": "Online"
    }), 200

# Start the engine!
if __name__ == '__main__':
    init_db()
    # Runs the server locally on port 5000
    app.run(port=5000, debug=True)
