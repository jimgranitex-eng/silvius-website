import os
from app import app

# This script expects ADMIN_API_KEY to be set in the environment. Do not
# hardcode secrets in scripts. Example (PowerShell):
#   $env:ADMIN_API_KEY = 'devkey'
c = app.test_client()
key = os.environ.get('ADMIN_API_KEY')
if not key:
	raise RuntimeError('ADMIN_API_KEY not set in environment')
res = c.get('/api/admin/backfill-revenue', headers={'X-Admin-Key': key})
print('GET', res.status_code, res.get_json())
res2 = c.post('/api/admin/backfill-revenue', headers={'X-Admin-Key': key})
print('POST', res2.status_code, res2.get_json())
