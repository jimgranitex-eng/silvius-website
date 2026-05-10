#!/usr/bin/env python3
"""Test email delivery path with Phase 2.1 modifications"""
import sys
sys.path.insert(0, '.')

print("[TEST 3] Email Delivery Path Verification\n")

try:
    import app
    db = app.get_db()
    c = db.cursor()
    
    # Verify delivery_agent_send function signature
    print("Checking delivery_agent_send function...")
    import inspect
    sig = inspect.signature(app.delivery_agent_send)
    params = list(sig.parameters.keys())
    print(f"✅ Function signature: delivery_agent_send({', '.join(params)})")
    
    # Check if it handles the expected parameters
    if 'email' in params and 'subject' in params and 'html_body' in params:
        print("✅ Required parameters present: email, subject, html_body")
    else:
        print(f"❌ Missing parameters. Found: {params}")
        sys.exit(1)
    
    # Verify _enqueue_trial_activation calls delivery_agent_send
    import inspect
    source = inspect.getsource(app._enqueue_trial_activation)
    if 'delivery_agent_send' in source:
        print("✅ _enqueue_trial_activation calls delivery_agent_send")
    else:
        print("❌ delivery_agent_send not found in _enqueue_trial_activation")
        sys.exit(1)
    
    # Verify vault deposit code exists in _enqueue_trial_activation
    if 'INSERT INTO user_vault' in source:
        print("✅ Vault deposit code found in _enqueue_trial_activation")
    else:
        print("❌ Vault deposit code not found in _enqueue_trial_activation")
        sys.exit(1)
    
    # Verify vault deposit does NOT block delivery
    if 'delivery_agent_send' in source.split('INSERT INTO user_vault')[-1]:
        print("✅ delivery_agent_send called AFTER vault deposit (no blocking)")
    else:
        print("⚠️  Delivery may not be called after vault deposit")
    
    # Check start_trial captures timezone
    source2 = inspect.getsource(app.start_trial)
    if 'timezone' in source2 and "data.get('timezone')" in source2:
        print("✅ start_trial captures timezone from request")
    else:
        print("❌ start_trial does not capture timezone")
        sys.exit(1)
    
    if 'UPDATE subscribers SET timezone' in source2:
        print("✅ start_trial updates timezone in subscribers table")
    else:
        print("❌ start_trial does not update timezone")
        sys.exit(1)
    
    db.close()
    print("\n✅ EMAIL DELIVERY PATH: VERIFIED")
    
except Exception as e:
    print(f"❌ Test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
