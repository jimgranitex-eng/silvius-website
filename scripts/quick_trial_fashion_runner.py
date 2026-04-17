import os
import importlib.util
import json

app_path = os.path.join(os.getcwd(), 'app.py')
spec = importlib.util.spec_from_file_location('silvius_app', app_path)
silvius = importlib.util.module_from_spec(spec)
spec.loader.exec_module(silvius)
app = silvius.app
ensure_basic_tables = silvius.ensure_basic_tables

ensure_basic_tables()
client = app.test_client()

print('Posting start-trial for Fashion...')
resp = client.post('/start-trial', json={'email': 'test-fashion+ci@example.com', 'topic': 'Fashion'})
print('start-trial status:', resp.status_code)
try:
    print('json:', json.dumps(resp.get_json()))
except Exception:
    print('raw:', resp.get_data(as_text=True)[:2000])

if resp.status_code == 200:
    token = resp.get_json().get('token')
    if token:
        print('\nFetching unlock-edition...')
        r2 = client.get(f'/api/unlock-edition?token={token}&accepted_terms=true')
        print('unlock status:', r2.status_code)
        out = r2.get_data(as_text=True)
        print('\n--- PORTAL HTML PREVIEW (first 1200 chars) ---\n')
        print(out[:1200])
    else:
        print('No token returned; cannot fetch portal.')
else:
    print('start-trial failed; aborting')
