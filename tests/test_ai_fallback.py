import os
import sys

# SET ENV VARS *BEFORE* IMPORTING APP TO FORCE THE FAILURE STATE
os.environ['GEMINI_API_KEY'] = 'dead_key_to_force_failure'
os.environ['GENAI_API_KEY'] = 'dead_key_to_force_failure'

# Now import the app logic
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import run_ai_task

def test_fallback_leak():
    raw_data = "This is raw market data scraped from a publisher. It contains facts and figures."
    secret_prompt = "CRITICAL RULES: You are a VIP Intelligence Analyst for Silvius Empire."
    
    print("Simulating Gemini API catastrophic failure...")
    result = run_ai_task(raw_data, secret_prompt)
    
    if secret_prompt in result or "VIP Intelligence Analyst" in result:
        print("[FATAL] Prompt leaked into fallback output! Isolation breached.")
        sys.exit(1)
    
    print("[PASS] Fallback successful. Prompt isolation held firm. No leaks detected.")
    sys.exit(0)

if __name__ == "__main__":
    test_fallback_leak()
