import os
import sys


def _load_local_env():
    """Best-effort `.env` loader so local live-fire runs pick up real keys."""
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    env_path = os.path.join(project_root, '.env')
    if not os.path.exists(env_path):
        return

    try:
        with open(env_path, 'r', encoding='utf-8') as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, value = line.split('=', 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception as exc:
        print(f"⚠️ Warning: could not load .env file: {exc}")


_load_local_env()

# 1. FORCE SIMULATION OFF
os.environ['ALLOW_SIMULATE_DELIVERY'] = '0'
os.environ['SIMULATE_DELIVERY'] = '0'

# Import app after modifying env so it picks up the strict setting
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from app import app, delivery_agent_send


def run_live_fire():
    print("=== SILVIUS EMPIRE: LIVE FIRE DELIVERY TEST ===")

    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        print("❌ FATAL: RESEND_API_KEY is missing from your environment variables.")
        print("   ACTION REQUIRED: You must add your real 're_...' key to your .env file")
        print("   or your terminal session before running a live test.")
        sys.exit(1)

    print("✅ Real Resend API Key detected.")

    sender_email = (os.environ.get('SENDER_EMAIL') or '').strip()
    if sender_email:
        print(f"✅ Sender identity configured: {sender_email}")
    else:
        print("⚠️ WARNING: SENDER_EMAIL is not set.")
        print("   app.py will fall back to 'admin@silvius.world'; if that sender/domain is not verified in Resend, the provider may reject the send.")

    print("🚀 Engaging live dispatch via api.resend.com...")

    test_email = "uubjin@gmail.com"
    subject = "Silvius Empire: Live Delivery Verified"
    html_body = '''
    <div style="background-color: #0f172a; padding: 40px; font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; color: #f8fafc; text-align: center;">
        <div style="max-width: 500px; margin: 0 auto; background-color: #1e293b; border-radius: 8px; overflow: hidden; border: 1px solid #10b981;">
            <div style="padding: 40px 30px;">
                <h2 style="margin-top: 0; color: #10b981; font-size: 20px; text-transform: uppercase; letter-spacing: 2px;">Live Fire Success</h2>
                <p style="color: #cbd5e1; font-size: 16px; line-height: 1.6; margin-bottom: 0;">
                    Option B is fully operational. The Silvius backend is successfully communicating with the Resend API and dispatching live intel to the outside world.
                </p>
            </div>
        </div>
    </div>
    '''

    # Execute the real send
    success = delivery_agent_send(test_email, subject, html_body)

    if success:
        print(f"✅ SUCCESS: Live email dispatched to {test_email}. Check your inbox.")
    else:
        print("❌ FAILED: The dispatch was rejected. Check the app.py terminal logs for the exact Resend API error.")


if __name__ == '__main__':
    run_live_fire()
