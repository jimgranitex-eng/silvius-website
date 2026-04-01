import os
import sys
import traceback
from pathlib import Path

os.environ.setdefault('SKIP_INIT_SEED', '1')

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

key = os.environ.get('ADMIN_API_KEY')
if not key:
    raise RuntimeError('ADMIN_API_KEY must be set in the environment before running test_delete_flow.py')

from app import app, execute_sql, fetch_one

c = app.test_client()
headers = {'X-Admin-Key': key}

print('Starting delete flow test')
try:
    execute_sql(
        "INSERT INTO subscribers (email, plan, join_date, status) VALUES (?, ?, ?, ?)",
        ('test-delete@example.com', 'trial', '2026-03-19', 'active'),
        commit=True,
    )
    row = fetch_one("SELECT id FROM subscribers WHERE email = ? LIMIT 1", ('test-delete@example.com',))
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
    row2 = fetch_one('SELECT id FROM subscribers WHERE id = ?', (sub_id,))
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
