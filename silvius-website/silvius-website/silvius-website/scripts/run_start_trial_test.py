import os
import importlib
import sys

# Ensure env for safe simulated delivery
os.environ.setdefault('ALLOW_SIMULATE_DELIVERY', '1')
os.environ.setdefault('ADMIN_API_KEY', 'devkey')

# Ensure repo root is on path
repo_root = os.path.dirname(os.path.dirname(__file__))
if repo_root and repo_root not in sys.path:
    sys.path.insert(0, repo_root)

mod = importlib.import_module('app')
app = getattr(mod, 'app')
client = app.test_client()

resp = client.post('/start-trial', json={'email': 'trial@example.com', 'topic': 'Food'})
try:
    body = resp.get_json()
except Exception:
    body = resp.data.decode('utf-8')[:1000]
print(resp.status_code)
print(body)
