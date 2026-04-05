import os
import importlib
# Enable simulation for this process
os.environ['SIMULATE_DELIVERY'] = '1'
os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'

# Import app and call delivery helper, with a safe fallback if the symbol isn't exposed
app = importlib.import_module('app')
delivery_agent_send = getattr(app, 'delivery_agent_send', None)
if delivery_agent_send is None:
    try:
        origin = importlib.import_module('origin_app')
        delivery_agent_send = getattr(origin, 'delivery_agent_send')
    except Exception:
        raise ImportError('delivery_agent_send not available in app or origin_app')

if __name__ == '__main__':
    ok = delivery_agent_send('uubjin@gmail.com', 'Simulated Welcome', '<p>This is a simulated welcome email.</p>')
    print('Simulated delivery result:', ok)
