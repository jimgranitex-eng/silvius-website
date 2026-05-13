import os, re, sys

root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
api_pattern = re.compile(r"(/api[^\s'\"<>\),]*)")
route_pattern = re.compile(r"@app.route\(\s*['\"]([^'\"]+)['\"]")

found = set()
files_scanned = 0
for dirpath, dirnames, filenames in os.walk(root):
    # Skip virtual or hidden directories
    if '/.git/' in dirpath or '/node_modules/' in dirpath:
        continue
    for fname in filenames:
        if not fname.lower().endswith(('.html', '.htm', '.js', '.jsx', '.ts', '.py', '.md', '.txt')):
            continue
        fpath = os.path.join(dirpath, fname)
        try:
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                text = f.read()
        except Exception:
            continue
        files_scanned += 1
        for m in api_pattern.findall(text):
            found.add(m.strip())

# parse app.py routes
app_routes = set()
app_py = os.path.join(root, 'app.py')
if os.path.exists(app_py):
    try:
        with open(app_py, 'r', encoding='utf-8', errors='ignore') as f:
            t = f.read()
        for m in route_pattern.findall(t):
            app_routes.add(m.strip())
    except Exception:
        pass

expected = sorted(found)
routes = sorted(app_routes)
missing = sorted([e for e in expected if e not in app_routes])

print(f"Files scanned: {files_scanned}\n")
print("=== Expected frontend endpoints (found in templates/assets/js/markdown) ===")
for e in expected:
    print(e)

print("\n=== Registered app routes (from app.py) ===")
for r in routes:
    print(r)

print("\n=== Missing endpoints (expected but not registered) ===")
for m in missing:
    print(m)

# write missing to a temp file for later use
out = os.path.join(root, 'tools', 'missing_endpoints.txt')
with open(out, 'w', encoding='utf-8') as f:
    for m in missing:
        f.write(m + '\n')

print(f"\nWrote {len(missing)} missing endpoints to {out}")
