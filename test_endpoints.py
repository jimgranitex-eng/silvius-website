import sys
sys.path.insert(0, r'C:\x\silvius-website')
import os
os.environ['ADMIN_API_KEY'] = 'test-key'
os.environ['DB_PATH'] = r'C:\x\silvius-website\silvius_data.db'

import app
print('Import OK')
with app.app.test_client() as c:
    resp = c.get('/api/admin/stats', headers={'X-Admin-Key': 'test-key'})
    print(f'/api/admin/stats: {resp.status_code}')
    resp = c.get('/api/admin/subscribers?limit=10', headers={'X-Admin-Key': 'test-key'})
    print(f'/api/admin/subscribers: {resp.status_code}')
    resp = c.get('/api/admin/seed-status', headers={'X-Admin-Key': 'test-key'})
    print(f'/api/admin/seed-status: {resp.status_code}')
    resp = c.get('/api/admin/schedule-board', headers={'X-Admin-Key': 'test-key'})
    print(f'/api/admin/schedule-board: {resp.status_code}')
    resp = c.get('/api/admin/growth/schedule?type=trial', headers={'X-Admin-Key': 'test-key'})
    print(f'/api/admin/growth/schedule: {resp.status_code}')
    resp = c.post('/api/admin/growth/lead/update', json={'email': 'test@test.com', 'service_type': 'standard'}, headers={'X-Admin-Key': 'test-key'})
    print(f'/api/admin/growth/lead/update: {resp.status_code}')