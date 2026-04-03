import app
for r in sorted(app.app.url_map.iter_rules(), key=lambda x: x.rule):
    print(f"{r.rule} -> methods={sorted(list(r.methods))}")
