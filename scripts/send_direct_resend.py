"""
Simple direct Resend API tester. Run locally with environment variables set:

$env:RESEND_API_KEY='<your_resend_api_key>'
$env:SENDER_EMAIL='admin@silvius.world'
$env:SENDER_DISPLAY_NAME='Silvius Empire'
python ./scripts/send_direct_resend.py you@example.com

This will POST directly to https://api.resend.com/emails and print the response.
"""
import os
import sys
import requests
import json

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('Usage: python scripts/send_direct_resend.py target@example.com')
        sys.exit(2)
    target = sys.argv[1]
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL')
    display = os.environ.get('SENDER_DISPLAY_NAME', 'Silvius Empire')
    if not api_key or not sender:
        print('Please set RESEND_API_KEY and SENDER_EMAIL in environment.')
        sys.exit(1)

    from_field = f"{display} <{sender}>"
    subject = 'Silvius: direct test'
    text = 'This is a direct resend API test from send_direct_resend.py'
    html = f"<p>{text}</p>"

    # Allow overriding the Resend API endpoint for local testing via RESEND_API
    url = os.environ.get('RESEND_API', 'https://api.resend.com/emails')
    payload = {
        'from': from_field,
        'to': target,
        'subject': subject,
        'text': text,
        'html': html,
    }
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=20)
        print('Status:', r.status_code)
        try:
            print(json.dumps(r.json(), indent=2))
        except Exception:
            print('Response text:', r.text[:2000])
    except Exception as e:
        print('Network/exception:', e)
        sys.exit(1)
