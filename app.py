import os
import datetime
import threading
import time
from functools import wraps
from flask import Flask, request, jsonify
from flask_cors import CORS
from square import Square
import requests
import base64
from bs4 import BeautifulSoup
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
import hmac
import hashlib

# 1. INITIALIZE ENGINE
app = Flask(__name__)
CORS(app)

# Application version for frontend visibility
VERSION = os.environ.get("APP_VERSION", "1.0.5 - Stabilization Alpha")

# Load both AI providers from environment
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")
GROK_KEY = os.environ.get("GROK_API_KEY")


def _normalize_database_url(url):
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


DATABASE_URL = _normalize_database_url(
    os.environ.get("DATABASE_URL", "sqlite:///empire_customers.db")
)
engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)

# Initialize Square Client
from square.environment import SquareEnvironment

square_env = os.environ.get("SQUARE_ENV", "sandbox").lower()
square_client = Square(
    token=os.environ.get('SQUARE_ACCESS_TOKEN'),
    environment=SquareEnvironment.PRODUCTION if square_env == "production" else SquareEnvironment.SANDBOX
)

# --- THE SILVIUS EXECUTIVE BOARD (C-SUITE) ---
STAFF_DNA = {
    "COO": "You are the General Manager. You coordinate executives, ensure operations run smoothly, and report to the human CEO.",
    "CCO": "You are the Chief Content Officer. You own editorial vision and draft high-quality AI newsletter content.",
    "CGO": "You are the Chief Growth Officer. You focus on subscriber acquisition via Reddit, SEO, and social channels.",
    "CRO": "You are the Chief Revenue Officer. You optimize funnel conversion and monetization strategy.",
    "SCOUT": "You are a Lead Generation Specialist. Find high-value conversations and potential prospects.",
    "SUCCESS": "You are the Onboarding Specialist. Make trial users feel welcomed and see clear value fast."
}

# --- AUTOPILOT STATE ---
autopilot_active = False
heartbeat_thread_started = False


def _chat_with(api_key, api_base, model, system_prompt, user_prompt):
    endpoint = f"{api_base.rstrip('/')}/chat/completions"
    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=45,
    )
    response.raise_for_status()
    data = response.json()
    return data["choices"][0]["message"]["content"]


def delegate_to_ai(system_prompt, user_prompt, role="Worker"):
    """Try Grok first; fallback to OpenAI."""
    if GROK_KEY:
        try:
            return _chat_with(
                GROK_KEY,
                "https://api.x.ai/v1",
                "grok-2-latest",
                system_prompt,
                user_prompt,
            )
        except Exception as grok_err:
            log_internal_comms("SYSTEM", f"GROK fallback triggered for {role}: {grok_err}")

    if OPENAI_KEY:
        fallback_model = "gpt-4o-mini"
        try:
            return _chat_with(
                OPENAI_KEY,
                "https://api.openai.com/v1",
                fallback_model,
                system_prompt,
                user_prompt,
            )
        except Exception as openai_err:
            return f"CRITICAL FAILURE: Both Grok and OpenAI failed for {role}. ({openai_err})"

    return f"CRITICAL FAILURE: No AI API keys configured for {role}."


def _admin_key_valid(req):
    configured = os.environ.get("ADMIN_API_KEY")
    # FAIL-CLOSED: If admin key is not configured, do NOT allow access.
    if not configured:
        return False

    header_key = req.headers.get("X-Admin-Key", "").strip()
    auth_header = req.headers.get("Authorization", "")
    bearer_key = ""
    if isinstance(auth_header, str) and auth_header.lower().startswith("bearer "):
        bearer_key = auth_header.split(" ", 1)[1].strip()
    return header_key == configured or bearer_key == configured


def require_admin_key(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        # If the system is not configured with an ADMIN_API_KEY, fail closed
        # without surfacing an internal server error to clients.
        if not os.environ.get("ADMIN_API_KEY"):
            return jsonify({"error": "unauthorized"}), 401

        if not _admin_key_valid(request):
            return jsonify({"error": "unauthorized"}), 401
        return func(*args, **kwargs)

    return wrapper

# 2. DATABASE SETUP
def init_db():
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS subscribers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    plan TEXT,
                    payment_id TEXT,
                    join_date TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS internal_comms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    sender TEXT,
                    message TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            '''))
        else:
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS subscribers (
                    id SERIAL PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    plan TEXT,
                    payment_id TEXT,
                    join_date TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS internal_comms (
                    id SERIAL PRIMARY KEY,
                    timestamp TEXT,
                    sender TEXT,
                    message TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            '''))


def log_internal_comms(sender, message):
    with engine.begin() as conn:
        conn.execute(
            text('INSERT INTO internal_comms (timestamp, sender, message) VALUES (:timestamp, :sender, :message)'),
            {"timestamp": str(datetime.datetime.now()), "sender": sender, "message": message}
        )


def executive_review(draft_content, agent_role):
    return delegate_to_ai(
        "You are the Silvius Empire COO. Review this draft from the " + agent_role + ". Ensure it is professional, human-like, and high-value. Output the final polished version only.",
        draft_content,
        "COO",
    )


def delivery_agent_send(target_email, subject, content, sender_name="newsletter"):
    """Industrial delivery agent via Resend API."""
    try:
        api_key = os.environ.get("RESEND_API_KEY")
        if not api_key:
            log_internal_comms("DELIVERY", "No RESEND_API_KEY configured.")
            return False

        # Controlled sender selection:
        # - RESEND_FORCE_ONBOARDING_FROM=true forces a one-off test sender
        # - prefer SENDER_EMAIL (verified sender) if set, fall back to RESEND_FROM_EMAIL
        # - fallback keeps local smoke tests possible
        force_onboarding = str(os.environ.get("RESEND_FORCE_ONBOARDING_FROM", "")).lower() in {"1", "true", "yes"}
        from_address = (
            "onboarding@resend.dev"
            if force_onboarding
            else os.environ.get("SENDER_EMAIL", os.environ.get("RESEND_FROM_EMAIL", "onboarding@resend.dev"))
        )
        response = requests.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": from_address,
                "to": [target_email],
                "subject": subject,
                "html": f"<p>{content}</p>",
            },
            timeout=20,
        )

        if response.ok:
            log_internal_comms("DELIVERY", f"Dispatched email from {from_address} to {target_email}")
            return True

        log_internal_comms("DELIVERY", f"Delivery failed: {response.status_code} {response.text}")
        return False
    except Exception as e:
        log_internal_comms("DELIVERY", f"System error: {e}")
        return False


def _daily_series(days=7):
    labels = []
    values = []
    today = datetime.date.today()
    with engine.connect() as conn:
        for offset in range(days - 1, -1, -1):
            day = today - datetime.timedelta(days=offset)
            day_str = day.isoformat()
            count = conn.execute(
                text("SELECT COUNT(*) FROM subscribers WHERE join_date = :d"),
                {"d": day_str},
            ).scalar() or 0
            labels.append(day.strftime("%a"))
            values.append(int(count))
    return labels, values

# 3. SQUARE WEBHOOK
@app.route('/square-webhook', methods=['POST'])
def square_webhook():
    # Fail-closed webhook verification: require SQUARE_WEBHOOK_SECRET
    secret = os.environ.get('SQUARE_WEBHOOK_SECRET')
    sig_hdr = request.headers.get('X-Square-Signature') or request.headers.get('x-square-signature')
    if not secret:
        log_internal_comms('SYSTEM', 'Webhook secret not configured; rejecting webhook')
        return jsonify({'error': 'Webhook not configured'}), 500

    # Verify HMAC-SHA256 of raw body.
    # Accept common header formats: hex, base64, and optional "sha256=" prefix.
    try:
        body = request.get_data() or b''
        digest = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).digest()
        expected_hex = digest.hex()
        expected_b64 = base64.b64encode(digest).decode('utf-8')
        provided = (sig_hdr or '').strip()
        if provided.lower().startswith('sha256='):
            provided = provided.split('=', 1)[1].strip()

        valid_sig = (
            hmac.compare_digest(provided, expected_hex)
            or hmac.compare_digest(provided, expected_b64)
        )
        if not provided or not valid_sig:
            log_internal_comms('SYSTEM', 'Webhook signature mismatch')
            return jsonify({'error': 'invalid signature'}), 401
    except Exception as e:
        log_internal_comms('SYSTEM', f'Webhook verification error: {e}')
        return jsonify({'error': 'verification failure'}), 500

    data = request.json or {}
    if data.get('type') == 'payment.updated':
        payment_data = data.get('data', {}).get('object', {}).get('payment', {})
        if payment_data.get('status') == 'COMPLETED':
            payer_email = (
                payment_data.get('buyer_email_address')
                or payment_data.get('buyer_details', {}).get('email_address')
                or payment_data.get('customer_details', {}).get('email_address')
            )
            payment_id = payment_data.get('id')
            if payer_email and payment_id:
                with engine.begin() as conn:
                    conn.execute(
                        text('''
                            INSERT INTO subscribers (email, payment_id, join_date)
                            VALUES (:email, :payment_id, :join_date)
                            ON CONFLICT(email) DO UPDATE SET payment_id = excluded.payment_id
                        '''),
                        {
                            "email": payer_email,
                            "payment_id": payment_id,
                            "join_date": str(datetime.date.today()),
                        }
                    )
                log_internal_comms("SYSTEM", f"Recorded payment for {payer_email}")
            else:
                log_internal_comms("SYSTEM", "Payment completed but payer email missing in webhook payload")
    return jsonify({"status": "received"}), 200

# 4. FREE TRIAL HELPER
@app.route('/start-trial', methods=['POST'])
def start_trial():
    try:
        data = request.json or {}
        email = (data.get('email') or '').strip().lower()
        if not email:
            return jsonify({"error": "Email required"}), 400
        if '@' not in email or '.' not in email.split('@')[-1]:
            return jsonify({"error": "Invalid email format"}), 400

        expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        try:
            with engine.begin() as conn:
                existing = conn.execute(
                    text("SELECT id FROM subscribers WHERE email = :email LIMIT 1"),
                    {"email": email}
                ).first()
                if existing:
                    return jsonify({"error": "You've already used your trial, buddy!"}), 400

                conn.execute(
                    text('''
                        INSERT INTO subscribers (email, plan, join_date)
                        VALUES (:email, :plan, :join_date)
                    '''),
                    {
                        "email": email,
                        "plan": f"Free Trial (Expires: {expiry})",
                        "join_date": str(datetime.date.today()),
                    }
                )
        except IntegrityError:
            return jsonify({"error": "You've already used your trial, buddy!"}), 400

        email_sent = False
        try:
            welcome_subject = "Welcome to the Silvius Empire"
            welcome_body = "Your 3-day trial is officially active. Our AI agents are currently compiling your first intelligence briefing. Stand by."
            email_sent = delivery_agent_send(email, welcome_subject, welcome_body, sender_name="newsletter")
        except Exception as mail_err:
            log_internal_comms("SUCCESS", f"Welcome email failed for {email}: {mail_err}")

        if email_sent:
            return jsonify({"status": "Success", "message": "Trial activated! Check your inbox.", "email_sent": True}), 200
        return jsonify({
            "status": "Success",
            "message": "Trial activated, but welcome email could not be sent yet. Please verify RESEND_API_KEY and SENDER_EMAIL.",
            "email_sent": False,
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 5. DASHBOARD STATS
@app.route('/api/stats', methods=['GET'])
def get_stats():
    with engine.connect() as conn:
        total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
        trial_subs = conn.execute(
            text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
            {"p": "Free Trial%"},
        ).scalar() or 0

    paid_subs = max(0, total_subs - trial_subs)
    conversion = round((paid_subs / total_subs) * 100, 2) if total_subs else 0.0
    return jsonify({
        "subscribers": total_subs,
        "revenue": total_subs * 9.99,
        "trial_subscribers": int(trial_subs),
        "paid_subscribers": int(paid_subs),
        "conversion_percent": conversion,
        "status": "Operational"
    }), 200


@app.route('/api/admin/analytics', methods=['GET'])
@require_admin_key
def admin_analytics():
    with engine.connect() as conn:
        total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
        trial_subs = conn.execute(
            text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
            {"p": "Free Trial%"},
        ).scalar() or 0
        paid_subs = max(0, total_subs - trial_subs)

    labels, daily_signups = _daily_series(days=7)
    estimated_daily_revenue = [round(v * 9.99, 2) for v in daily_signups]

    conversion = round((paid_subs / total_subs) * 100, 2) if total_subs else 0.0
    return jsonify({
        "labels": labels,
        "daily_signups": daily_signups,
        "estimated_daily_revenue": estimated_daily_revenue,
        "totals": {
            "subscribers": int(total_subs),
            "trial_subscribers": int(trial_subs),
            "paid_subscribers": int(paid_subs),
            "conversion_percent": conversion,
            "estimated_revenue": round(total_subs * 9.99, 2),
        },
    }), 200


@app.route('/api/admin/subscribers', methods=['GET'])
@require_admin_key
def admin_subscribers():
    limit = min(max(int(request.args.get('limit', 100)), 1), 500)
    with engine.connect() as conn:
        rows = conn.execute(
            text('''
                SELECT email, COALESCE(plan, 'Unknown') AS plan, COALESCE(join_date, '') AS join_date
                FROM subscribers
                ORDER BY id DESC
                LIMIT :limit
            '''),
            {"limit": limit},
        ).fetchall()

    return jsonify([
        {"email": row[0], "plan": row[1], "join_date": row[2]}
        for row in rows
    ]), 200


@app.route('/api/admin/subscribers/today', methods=['GET'])
@require_admin_key
def admin_subscribers_today():
    today = str(datetime.date.today())
    limit = min(max(int(request.args.get('limit', 500)), 1), 1000)
    with engine.connect() as conn:
        rows = conn.execute(
            text('''
                SELECT email, COALESCE(plan, 'Unknown') AS plan, COALESCE(join_date, '') AS join_date
                FROM subscribers
                WHERE join_date = :today
                ORDER BY id DESC
                LIMIT :limit
            '''),
            {"today": today, "limit": limit}
        ).fetchall()

    return jsonify([
        {"email": row[0], "plan": row[1], "join_date": row[2]}
        for row in rows
    ]), 200


@app.route('/api/system-status', methods=['GET'])
def system_status():
    try:
        with engine.connect() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
            row = conn.execute(text('SELECT value FROM settings WHERE key = :k'), {"k": "theme"}).fetchone()
            theme = row[0] if row else "General AI Automation"
        return jsonify({
            "version": VERSION,
            "server_time": str(datetime.datetime.now().time())[:8],
            "subscribers": int(total_subs),
            "theme": theme,
        }), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'system-status error: {e}')
        return jsonify({"error": "internal error"}), 500


@app.route('/api/admin/resend-welcome', methods=['POST'])
@require_admin_key
def admin_resend_welcome():
    try:
        data = request.json or {}
        email = (data.get('email') or '').strip().lower()
        if not email:
            return jsonify({"error": "email is required"}), 400

        ok = delivery_agent_send(email, "Welcome — Silvius Empire", "Resending your welcome message.", sender_name="newsletter")
        if ok:
            log_internal_comms('DELIVERY', f'Resent welcome to {email}')
            return jsonify({"status": "resent"}), 200
        else:
            return jsonify({"error": "delivery failed"}), 502
    except Exception as e:
        log_internal_comms('DELIVERY', f'Resend error: {e}')
        return jsonify({"error": "internal error"}), 500


@app.route('/api/storefront-preview', methods=['GET'])
def storefront_preview():
    with engine.connect() as conn:
        total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0

    topic = (request.args.get('topic') or 'AI Intelligence').strip()
    audience_tier = "early operators" if total_subs < 50 else "growth-focused founders"
    ai_preview = delegate_to_ai(
        "You are a master copywriter. Write a 2-sentence teaser for a newsletter and end with a subtle cliffhanger.",
        f"Topic: {topic}. Audience: {audience_tier}. Keep it concise and high-converting.",
        "CCO",
    )

    fallback_preview = (
        f"Today in {topic}: operators are quietly adopting AI systems that cut busywork and boost outcomes. "
        "Tomorrow's winners are the teams moving now before this edge becomes standard."
    )
    preview = ai_preview if ai_preview and not ai_preview.startswith("CRITICAL FAILURE") else fallback_preview

    return jsonify({
        "topic": topic.title(),
        "preview": preview,
        "headline": "Your unfair edge in AI starts before breakfast.",
        "subheadline": f"Built for {audience_tier}. Trusted by {total_subs} subscribers and growing daily.",
        "cta": "Start My 3-Day Trial"
    }), 200


@app.route('/api/office/test-fire', methods=['POST'])
@require_admin_key
def office_test_fire():
    data = request.json or {}
    raw_emails = data.get('emails', [])
    subject = (data.get('subject') or 'Silvius Empire Test Fire').strip()
    content = (data.get('content') or 'This is a controlled test send from the Silvius Empire.').strip()

    if isinstance(raw_emails, str):
        emails = [item.strip() for item in raw_emails.split(',') if item.strip()]
    elif isinstance(raw_emails, list):
        emails = [str(item).strip() for item in raw_emails if str(item).strip()]
    else:
        emails = []

    if not emails:
        return jsonify({"error": "emails must be a non-empty list or comma-separated string"}), 400

    sent = []
    failed = []

    for raw_email in emails[:25]:
        target = str(raw_email).strip().lower()
        if not target or '@' not in target:
            failed.append({"email": target, "reason": "invalid email format"})
            continue

        ok = delivery_agent_send(target, subject, content, sender_name="ops")
        if ok:
            sent.append(target)
        else:
            failed.append({"email": target, "reason": "delivery failed"})

    log_internal_comms("SYSTEM", f"TEST FIRE completed. Sent={len(sent)} Failed={len(failed)}")
    return jsonify({
        "status": "completed",
        "sent_count": len(sent),
        "failed_count": len(failed),
        "sent": sent,
        "failed": failed
    }), 200

# 6. SERVICE AGENT DEPLOYMENT
@app.route('/api/service/deploy', methods=['POST'])
@require_admin_key
def deploy_service_agent():
    data = request.json or {}
    user_issue = data.get('issue')

    if not user_issue:
        return jsonify({"error": "Issue is required."}), 400

    response = delegate_to_ai(
        "You are a Service Agent in the Silvius Empire. Solve issues instantly.",
        user_issue,
        "SUCCESS",
    )

    return jsonify({"agent_response": response}), 200


@app.route('/api/scout/reddit', methods=['GET'])
def reddit_scout():
    search_url = "https://www.google.com/search?q=site:reddit.com+best+ai+newsletter+2026"
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}

    response = requests.get(search_url, headers=headers, timeout=20)
    soup = BeautifulSoup(response.text, 'html.parser')

    leads = []
    for result in soup.find_all('div', class_='tF2Cxc')[:3]:
        title_el = result.find('h3')
        link_el = result.find('a')
        if not title_el or not link_el:
            continue
        leads.append({
            "title": title_el.get_text(strip=True),
            "link": link_el.get('href'),
            "status": "Hot Lead"
        })

    log_internal_comms("SCOUT", f"Reddit scout found {len(leads)} lead(s)")
    return jsonify(leads), 200


@app.route('/api/internal/send-mail', methods=['POST'])
@require_admin_key
def internal_mail_system():
    data = request.json or {}
    worker_draft = data.get('draft')
    worker_role = data.get('role', 'UNKNOWN')

    if not worker_draft:
        return jsonify({"error": "draft is required"}), 400

    final_copy = executive_review(worker_draft, worker_role)
    log_internal_comms("COO", f"Approved draft from {worker_role}")
    return jsonify({"final_message": final_copy, "status": "Approved by COO"}), 200


@app.route('/api/office/collaborate', methods=['POST'])
@require_admin_key
def office_collaboration():
    data = request.json or {}
    task = data.get('task')
    worker_role = data.get('role', 'SCOUT')

    if not task:
        return jsonify({"error": "task is required"}), 400
    if worker_role not in STAFF_DNA:
        return jsonify({"error": "invalid role"}), 400

    draft = delegate_to_ai(STAFF_DNA[worker_role], task, worker_role)
    final_text = delegate_to_ai(
        STAFF_DNA["COO"],
        f"Review this draft from the {worker_role}: {draft}",
        "COO",
    )
    log_internal_comms("COO", f"Collaboration review completed for {worker_role}")

    return jsonify({
        "status": "Task Completed",
        "worker_draft": draft,
        "executive_final": final_text,
        "timestamp": str(datetime.datetime.now())
    }), 200


@app.route('/api/office/issue-order', methods=['POST'])
@require_admin_key
def issue_order():
    data = request.json or {}
    master_command = data.get('command')
    if not master_command:
        return jsonify({"error": "command is required"}), 400

    # 1) COO builds strategic plan
    coo_plan = delegate_to_ai(
        STAFF_DNA["COO"],
        f"The CEO orders: '{master_command}'. Break this into two tasks. Assign the lead generation/growth task to the CGO.",
        "COO",
    )
    log_internal_comms("COO", coo_plan)

    # 2) CGO executes growth
    cgo_execution = delegate_to_ai(
        STAFF_DNA["CGO"],
        f"The COO has issued this plan: '{coo_plan}'. Execute your Growth portion NOW. Identify 3 specific target lead profiles or marketing channels we should attack today based on the CEO's order.",
        "CGO",
    )
    log_internal_comms("CGO", cgo_execution)

    # 3) CCO drafts content from growth findings
    cco_draft = delegate_to_ai(
        STAFF_DNA["CCO"],
        f"The CGO has identified this target audience: '{cgo_execution}'. Draft a short, high-value AI newsletter edition (2-3 paragraphs max) tailored specifically to them. Make it engaging, authoritative, and ready to send.",
        "CCO",
    )
    log_internal_comms("CCO", cco_draft)

    return jsonify({
        "status": "Full Assembly Line Executed",
        "coo_plan": coo_plan,
        "timestamp": str(datetime.datetime.now())
    }), 200


@app.route('/api/office/comms', methods=['GET'])
@require_admin_key
def get_comms():
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text('SELECT timestamp, sender, message FROM internal_comms ORDER BY id DESC LIMIT 10')
            ).fetchall()
    except Exception:
        rows = []

    return jsonify([
        {"time": row[0], "sender": row[1], "message": row[2]}
        for row in rows
    ]), 200


@app.route('/api/office/theme', methods=['GET', 'POST'])
def manage_theme():
    try:
        if request.method == 'POST':
            # POST requires admin authentication
            if not os.environ.get("ADMIN_API_KEY"):
                return jsonify({"error": "unauthorized"}), 401
            if not _admin_key_valid(request):
                return jsonify({"error": "unauthorized"}), 401
            data = request.json or {}
            new_theme = (data.get('theme') or '').strip()
            if not new_theme:
                return jsonify({"error": "theme required"}), 400

            with engine.begin() as conn:
                # simple upsert: delete then insert (works across SQLite/Postgres)
                conn.execute(text('DELETE FROM settings WHERE key = :k'), {"k": "theme"})
                conn.execute(text('INSERT INTO settings (key, value) VALUES (:k, :v)'), {"k": "theme", "v": new_theme})

            log_internal_comms("SYSTEM", f"Editorial Mandate set to: {new_theme}")
            return jsonify({"status": "updated"}), 200

        # GET
        with engine.connect() as conn:
            row = conn.execute(text('SELECT value FROM settings WHERE key = :k'), {"k": "theme"}).fetchone()
        theme = row[0] if row else "General AI Automation"
        return jsonify({"theme": theme}), 200
    except Exception as e:
        log_internal_comms("SYSTEM", f"Theme API error: {e}")
        return jsonify({"error": "internal error"}), 500


@app.route('/api/office/autopilot', methods=['POST'])
@require_admin_key
def toggle_autopilot():
    global autopilot_active
    data = request.json or {}
    autopilot_active = bool(data.get('active', False))
    status = "ENGAGED" if autopilot_active else "DISABLED"
    log_internal_comms("SYSTEM", f"CEO has {status} Autonomous Mode.")
    return jsonify({"status": status}), 200


@app.route('/api/cron/trigger', methods=['POST', 'GET'])
@require_admin_key
def cron_trigger():
    try:
        autonomous_assembly_line()
        return jsonify({"status": "Autopilot cycle completed successfully."}), 200
    except Exception as err:
        log_internal_comms("SYSTEM", f"CRON TRIGGER ERROR: {err}")
        return jsonify({"error": "Failed to run assembly line."}), 500


def generate_intelligence_report():
    today = str(datetime.date.today())
    with engine.connect() as conn:
        daily_subs = conn.execute(
            text("SELECT COUNT(*) FROM subscribers WHERE join_date = :today"),
            {"today": today}
        ).scalar() or 0

    report_prompt = (
        f"Today, the Silvius Empire acquired {daily_subs} new subscribers. "
        "Summarize operational success and provide one strategic goal for tomorrow."
    )
    summary = delegate_to_ai(STAFF_DNA["COO"], report_prompt, "COO")
    log_internal_comms("COO", f"INTEL REPORT: {summary}")


def autonomous_assembly_line():
    log_internal_comms("SYSTEM", "AUTOPILOT: Initiating 4-Hour Routine Cycle...")

    coo_plan = delegate_to_ai(
        STAFF_DNA["COO"],
        "AUTOPILOT IS ON. Generate a random, highly specific target audience for today's AI newsletter acquisition. Assign the lead generation to the CGO and the writing to the CCO.",
        "COO",
    )
    log_internal_comms("COO", coo_plan)

    cgo_execution = delegate_to_ai(
        STAFF_DNA["CGO"],
        f"Execute this COO plan: '{coo_plan}'. Find 3 specific lead profiles.",
        "CGO",
    )
    log_internal_comms("CGO", cgo_execution)

    cco_draft = delegate_to_ai(
        STAFF_DNA["CCO"],
        f"The CGO found these leads: '{cgo_execution}'. Write a 2-paragraph newsletter tailored to them.",
        "CCO",
    )
    log_internal_comms("CCO", cco_draft)


def office_heartbeat():
    global autopilot_active
    while True:
        time.sleep(14400)
        if autopilot_active:
            try:
                autonomous_assembly_line()
            except Exception as hb_err:
                log_internal_comms("SYSTEM", f"AUTOPILOT ERROR: {hb_err}")


def start_heartbeat_if_enabled():
    global heartbeat_thread_started
    enabled = str(os.environ.get("ENABLE_AUTOPILOT_HEARTBEAT", "")).lower() in {"1", "true", "yes"}
    if not enabled or heartbeat_thread_started:
        return

    heartbeat_thread = threading.Thread(target=office_heartbeat, daemon=True)
    heartbeat_thread.start()
    heartbeat_thread_started = True
    log_internal_comms("SYSTEM", "Autopilot heartbeat thread started.")


def bootstrap_runtime():
    init_db()
    start_heartbeat_if_enabled()


bootstrap_runtime()

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)