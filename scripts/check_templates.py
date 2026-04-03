#!/usr/bin/env python3
"""Check that templates referenced via render_template() exist.
Exits with code 0 if all referenced templates are present, non-zero otherwise.
"""
import re
import glob
import os
import sys

pattern = re.compile(r"render_template\(\s*['\"]([^'\"]+)['\"]")

pyfiles = glob.glob("**/*.py", recursive=True)
refs = set()
for p in pyfiles:
    try:
        with open(p, "r", encoding="utf-8") as f:
            s = f.read()
    except Exception:
        continue
    for m in pattern.findall(s):
        refs.add(m)

missing = []
for t in refs:
    tp = os.path.join("templates", t)
    if not os.path.exists(tp):
        missing.append(t)

if missing:
    print("Missing templates referenced by render_template():")
    for m in missing:
        print(" -", m)
    sys.exit(2)

print("All referenced templates exist.")
