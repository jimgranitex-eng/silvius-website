
import os
import re

root = os.path.dirname(os.path.abspath(__file__))
code_exts = (".py", ".js", ".html")
skip_dirs = {"node_modules", "__pycache__", ".git", "merge_baks", "archive", "silvius-website"}
version_pattern = re.compile(r"v[0-9]+\.[0-9]+[a-z\.]*", re.IGNORECASE)

findings = []

for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = [d for d in dirnames if d not in skip_dirs]
    for fname in filenames:
        if not fname.endswith(code_exts):
            continue
        fpath = os.path.join(dirpath, fname)
        relpath = os.path.relpath(fpath, root)
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for lineno, line in enumerate(f, 1):
                    matches = version_pattern.findall(line)
                    if matches:
                        for m in matches:
                            findings.append((relpath, lineno, m, line.strip()[:120]))
        except Exception:
            pass

# Group by file
from collections import defaultdict
by_file = defaultdict(list)
for relpath, lineno, ver, context in findings:
    by_file[relpath].append((lineno, ver, context))

# Print results
for fpath in sorted(by_file.keys()):
    items = by_file[fpath]
    print("=" * 70)
    print("FILE: " + fpath + " (" + str(len(items)) + " version refs)")
    print("=" * 70)
    for lineno, ver, context in items:
        flag = ""
        if ver not in ["v7.3.1"]:
            flag = " <<< STALE"
        print("  L" + str(lineno) + " | " + ver + " | " + context + flag)
    print()
