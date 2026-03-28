import os, traceback, importlib
os.environ['SIMULATE_DELIVERY'] = '1'
try:
    app = importlib.import_module('app')
    # Force simulation mode on the module in case it's hardcoded
    try:
        setattr(app, 'SIMULATE_DELIVERY', True)
    except Exception:
        pass
    if not hasattr(app, 'delivery_agent_send'):
        print('App imported but delivery_agent_send not found; available names:')
        print([n for n in dir(app) if n.startswith('delivery')][:50])
    else:
        ok = app.delivery_agent_send('test@example.com', 'Simulated Welcome', '<p>This is a simulated welcome email.</p>')
        print('Simulated delivery result:', ok)
except Exception:
    traceback.print_exc()
