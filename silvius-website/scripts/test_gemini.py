import os
import sys

print("=== SILVIUS AI IGNITION DIAGNOSTIC ===")

# 1. Check SDK
try:
    import google.generativeai as genai
    print("[OK] google-generativeai SDK is installed.")
except ImportError:
    print("[FAIL] SDK is missing. Render did not install 'google-generativeai'.")
    sys.exit(1)

# 2. Check API Key
api_key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GENAI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
if not api_key:
    print("[FAIL] API Key is MISSING from environment variables.")
    sys.exit(1)
else:
    print(f"[OK] API Key found (Starts with: {api_key[:5]}...)")

# 3. Test Connection
try:
    genai.configure(api_key=api_key)
    print("[...] Attempting to contact Gemini AI...")
    # Try 1.5 flash, fallback to 1.0 pro
    try:
        model = genai.GenerativeModel('gemini-1.5-flash')
        response = model.generate_content("Respond with exactly one word: 'ONLINE'")
    except Exception:
        model = genai.GenerativeModel('gemini-1.0-pro')
        response = model.generate_content("Respond with exactly one word: 'ONLINE'")
        
    print(f"[SUCCESS] AI Engine is {response.text.strip()}.")
except Exception as e:
    print(f"[FAIL] API Call Rejected by Google. Reason:\n{str(e)}")
