import os, traceback
os.environ['SIMULATE_DELIVERY'] = '1'
try:
    import app
    print('Imported app, has delivery_agent_send:', hasattr(app, 'delivery_agent_send'))
except Exception:
    traceback.print_exc()
