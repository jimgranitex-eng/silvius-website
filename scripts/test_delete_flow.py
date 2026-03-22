import os
import sys
import traceback
import types
# Avoid redis import side-effects during tests
sys.modules['redis'] = types.SimpleNamespace(from_url=lambda url: None)

# Require ADMIN_API_KEY to be set in the environment for tests; do not hardcode.
key = os.environ.get('ADMIN_API_KEY')
if not key:
    raise RuntimeError('Set ADMIN_API_KEY in environment before running this test')

# Ensure the project root is first on sys.path so we import the local `app` module
sys.path.insert(0, os.getcwd())
from app import app, engine, text

c = app.test_client()
headers = {'X-Admin-Key': key}

print('Starting delete flow test')
try:
    with engine.begin() as conn:
        # Insert a test subscriber
        conn.execute(text("INSERT INTO subscribers (email, plan, join_date) VALUES (:email, :plan, :join_date)"),
                     {'email': 'test-delete@example.com', 'plan': 'trial', 'join_date': '2026-03-19'})
        row = conn.execute(text("SELECT id FROM subscribers WHERE email = :email LIMIT 1"), {'email': 'test-delete@example.com'}).fetchone()
        if not row:
            print('Failed to insert test subscriber')
            sys.exit(2)
        sub_id = int(row[0])
        print('Inserted subscriber id=', sub_id)

    # Call DELETE endpoint
    resp = c.delete(f'/api/subscribers/{sub_id}', headers=headers)
    print('/api/subscribers/{0} ->'.format(sub_id), resp.status_code)
    try:
        print(resp.get_json())
    except Exception:
        pass

    # Verify deletion
    with engine.connect() as conn:
        row2 = conn.execute(text('SELECT id FROM subscribers WHERE id = :id'), {'id': sub_id}).fetchone()
        if row2:
            print('Subscriber still present after delete!')
            sys.exit(3)
        else:
            print('Subscriber successfully deleted.')
except Exception as e:
    print('Test failed:', e)
    traceback.print_exc()
    sys.exit(1)

print('Delete flow test completed')
