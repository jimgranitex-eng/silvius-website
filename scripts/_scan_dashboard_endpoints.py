import re
from pathlib import Path

admin = Path(r"C:\jimgranitex-eng\silvius-website\templates\admin.html").read_text(encoding="utf-8", errors="ignore")
app = Path(r"C:\jimgranitex-eng\silvius-website\app.py").read_text(encoding="utf-8", errors="ignore")

admin_paths = sorted(set(re.findall(r"['\"](/api/[^'\"\s)]+)", admin)))
app_paths = sorted(set(re.findall(r"@app\.route\('([^']+)'", app)))
app_api = sorted([p for p in app_paths if p.startswith('/api/')])
missing = [p for p in admin_paths if p not in app_api and '<' not in p]

print("ADMIN PATHS", len(admin_paths))
for p in admin_paths:
    print(p)
print("\nAPP API ROUTES", len(app_api))
for p in app_api:
    print(p)
print("\nMISSING IN APP", len(missing))
for p in missing:
    print(p)
