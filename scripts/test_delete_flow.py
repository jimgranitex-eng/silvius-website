import os
import sys
import traceback
from pathlib import Path

__test__ = False

os.environ.setdefault('SKIP_INIT_SEED', '1')

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app, execute_sql, fetch_one


def main() -> int:
    key = os.environ.get('ADMIN_API_KEY')
    if not key:
        print('❌ ADMIN_API_KEY must be set in the environment before running test_delete_flow.py')
        return 1

    client = app.test_client()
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
            return 2

        sub_id = int(row[0])
        print('Inserted subscriber id=', sub_id)

        resp = client.delete(f'/api/subscribers/{sub_id}', headers=headers)
        print('/api/subscribers/{0} ->'.format(sub_id), resp.status_code)
        try:
            print(resp.get_json())
        except Exception:
            pass

        row2 = fetch_one('SELECT id FROM subscribers WHERE id = ?', (sub_id,))
        if row2:
            print('Subscriber still present after delete!')
            return 3

        print('Subscriber successfully deleted.')
        print('Delete flow test completed')
        return 0
    except Exception as e:
        print('Test failed:', e)
        traceback.print_exc()
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
