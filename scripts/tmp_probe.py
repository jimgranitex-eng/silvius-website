from app import app

paths = [
    ('GET','/api/health',None),
    ('POST','/api/fleet/deploy',{'division':'6','count':5}),
    ('POST','/api/admin/kill-switch',{}),
    ('GET','/api/admin/agents',None),
]

with app.test_client() as c:
    print('=== RUNTIME PROBE ===')
    for method,path,payload in paths:
        if method == 'GET':
            r = c.get(path)
        else:
            r = c.post(path, json=payload or {})
        txt = r.get_data(as_text=True)
        print(f"{method} {path} -> {r.status_code} | {txt[:200]}")
