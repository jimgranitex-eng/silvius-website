
import os
files = [
    ('app.py', os.path.getsize('app.py')),
    ('dashboard_routes.py', os.path.getsize('dashboard_routes.py')),
    ('dashboard_helpers.py', os.path.getsize('dashboard_helpers.py')),
    ('templates/admin.html', os.path.getsize('templates/admin.html')),
    ('index.html', os.path.getsize('index.html')),
    ('requirements.txt', os.path.getsize('requirements.txt')),
]
for n, s in files:
    print(f'{n}: {s/1024:.1f}KB ({s} bytes)')
