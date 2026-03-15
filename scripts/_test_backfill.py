import os
os.environ['ADMIN_API_KEY']='devkey'
from app import app
c=app.test_client()
res=c.get('/api/admin/backfill-revenue', headers={'X-Admin-Key':'devkey'})
print('GET', res.status_code, res.get_json())
res2=c.post('/api/admin/backfill-revenue', headers={'X-Admin-Key':'devkey'})
print('POST', res2.status_code, res2.get_json())
