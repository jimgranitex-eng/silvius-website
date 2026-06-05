
import os
import re

root = os.path.dirname(os.path.abspath(__file__))
code_exts = (".py", ".js", ".html")
skip_dirs = {"node_modules", "__pycache__", ".git", "merge_baks", "archive", "silvius-website", ".venv", "venv", "env"}
skip_files = {"_code_version_scan.py", "_code_version_scan2.py", "_db_check.py", "_db_check2.py", "_db_deep_check.py", "_migrate_db.py", "_migrate_backup_db.py"}
version_pattern = re.compile(r"\bv[0-9]+\.[0-9]+(?:\.[0-9]+)?[a-z]*\b")

# Canonical versions that are OK
ok_versions = {"v7.3.1"}

# Versions that are intentional historical/subsystem labels (not engine version)
subsystem_versions = {"v7.1.0", "v6.4"}

findings = []

for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = [d for d in dirnames if d not in skip_dirs]
    for fname in filenames:
        if not fname.endswith(code_exts):
            continue
        if fname in skip_files:
            continue
        fpath = os.path.join(dirpath, fname)
        relpath = os.path.relpath(fpath, root)
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for lineno, line in enumerate(f, 1):
                    matches = version_pattern.findall(line)
                    if matches:
                        for m in matches:
                            if m in ok_versions or m in subsystem_versions:
                                continue
                            findings.append((relpath, lineno, m, line.strip()[:140]))
        except Exception:
            pass

from collections import defaultdict
by_file = defaultdict(list)
for relpath, lineno, ver, context in findings:
    by_file[relpath].append((lineno, ver, context))

print("=" * 70)
print("SILVIUS CODE-ONLY VERSION FORENSIC SCAN")
print("Canonical version: v7.3.1 | 2026-06-05 | stable")
print("Scanned: .py, .js, .html (excluding .venv, archives, utility scripts)")
print("=" * 70)

if not findings:
    print("\n*** ZERO STALE VERSION REFERENCES FOUND ***")
    print("*** ALL CODE FILES ALIGNED TO v7.3.1 ***")
else:
    for fpath in sorted(by_file.keys()):
        items = by_file[fpath]
        print("\nFILE: " + fpath + " (" + str(len(items)) + " stale refs)")
        print("-" * 50)
        for lineno, ver, context in items:
            print("  L" + str(lineno) + " | " + ver + " | " + context)

    print("\n" + "=" * 70)
    print("TOTAL STALE REFS: " + str(len(findings)))
    print("=" * 70)
