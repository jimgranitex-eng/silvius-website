import os, traceback
os.environ['SIMULATE_DELIVERY']='1'
try:
    import app
    names = [n for n in dir(app) if 'delivery' in n.lower() or 'send' in n.lower()]
    print('filtered names:', names)
    print('delivery_agent_send present:', 'delivery_agent_send' in dir(app))
    print('total attrs:', len(dir(app)))
    print('some attrs sample:', dir(app)[:40])
except Exception:
    traceback.print_exc()
