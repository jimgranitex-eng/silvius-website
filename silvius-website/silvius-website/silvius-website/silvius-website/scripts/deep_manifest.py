#!/usr/bin/env python3
"""
Deep manifest generator for Silvius repo.
Generates AUDIT_DEEP_MANIFEST.json with:
 - list of files (path, size, sha256, ext, is_binary, snippet)
 - duplicates by content
 - filename duplicates
 - reference map (which files reference which filenames)
 - template includes
 - secret heuristic hits
 - conflict markers
 - python syntax errors

Run from repo root via: python scripts/deep_manifest.py
"""
import os
import sys
import hashlib
import json
import re
import time
import py_compile

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
OUT_PATH = os.path.join(BASE_DIR, 'AUDIT_DEEP_MANIFEST.json')
IGNORE_DIRS = {'.git', '.venv', '__pycache__', '.pytest_cache', 'archive', 'backups', '.github'}

file_entries = []
content_map = {}

def is_ignored(path):
    parts = os.path.normpath(path).split(os.sep)
    return any(p in IGNORE_DIRS for p in parts)

for root, dirs, files in os.walk(BASE_DIR):
    if is_ignored(root):
        # avoid walking ignored dirs
        dirs[:] = []
        continue
    for name in files:
        full = os.path.join(root, name)
        rel = os.path.relpath(full, BASE_DIR).replace('\\', '/')
        # skip the output file itself
        if rel == os.path.basename(OUT_PATH):
            continue
        try:
            with open(full, 'rb') as f:
                data = f.read()
        except Exception as e:
            # unreadable file (binary or permission), still record minimal
            file_entries.append({'path': rel, 'size': 0, 'sha256': None, 'ext': os.path.splitext(name)[1].lower(), 'is_binary': True, 'snippet': '', 'mtime': 0})
            continue
        size = len(data)
        sha = hashlib.sha256(data).hexdigest()
        is_binary = b'\x00' in data
        text = ''
        try:
            text = data.decode('utf-8')
        except Exception:
            try:
                text = data.decode('latin1')
            except Exception:
                text = ''
        snippet = text[:5000]
        mtime = int(os.path.getmtime(full))
        entry = {'path': rel, 'size': size, 'sha256': sha, 'ext': os.path.splitext(name)[1].lower(), 'is_binary': is_binary, 'snippet': snippet, 'mtime': mtime}
        file_entries.append(entry)
        content_map[rel] = text

# duplicates by sha
hash_map = {}
for e in file_entries:
    if e['sha256'] is None:
        continue
    hash_map.setdefault(e['sha256'], []).append(e['path'])
duplicates = [v for v in hash_map.values() if len(v) > 1]

# name duplicates
name_map = {}
for e in file_entries:
    b = os.path.basename(e['path'])
    name_map.setdefault(b, []).append(e['path'])
name_duplicates = {k:v for k,v in name_map.items() if len(v) > 1}

# references: naive substring filename search (could be noisy)
references = {e['path']: [] for e in file_entries}
paths = [e['path'] for e in file_entries]
filenames = [os.path.basename(p) for p in paths]

for target in paths:
    tname = os.path.basename(target)
    for other in paths:
        if other == target:
            continue
        txt = content_map.get(other, '')
        if not txt:
            continue
        # heuristics: full path, /assets/, filename match or templates include
        if ('/' + tname) in txt or (' ' + tname) in txt or (tname in txt and ('/assets/' in txt or 'render_template' in txt or 'send_from_directory' in txt or 'include' in txt)):
            references[target].append(other)

# jinja template includes
template_includes = {}
jinja_re = re.compile(r"{%\s*(?:include|extends)\s*['\"]([^'\"]+)['\"]\s*%}")
for p, txt in content_map.items():
    if not txt:
        continue
    m = jinja_re.findall(txt)
    if m:
        template_includes[p] = m

# secret heuristics
secret_patterns = [
    re.compile(r'AKIA[0-9A-Z]{16}'),
    re.compile(r'-----BEGIN (?:RSA |OPENSSH |PRIVATE )?PRIVATE KEY-----'),
    re.compile(r"(?i)(?:api|openai|resend|gemini|anthropic|aws|secret)[ _-]*(?:key|token|secret|api)[\s:=]{0,3}['\"]?([A-Za-z0-9_\-+/=]{8,})"),
    re.compile(r'Bearer\s+[A-Za-z0-9\-._~+/]+=*'),
]
secret_hits = []
for p, txt in content_map.items():
    if not txt:
        continue
    for pat in secret_patterns:
        for mo in pat.finditer(txt):
            secret_hits.append({'path': p, 'pattern': pat.pattern, 'match': mo.group(0)[:160]})

# conflict markers
conflicts = []
for p, txt in content_map.items():
    if not txt:
        continue
    if '<<<<<<<' in txt or '>>>>>>>' in txt or '\n=======' in txt:
        # capture small context
        lines = []
        for i, line in enumerate(txt.splitlines()[:400]):
            if '<<<<<<<' in line or '>>>>>>>' in line or '=======' in line:
                lines.append({'lineno': i+1, 'line': line[:200]})
        conflicts.append({'path': p, 'markers': lines})

# python syntax errors
syntax_errors = []
for e in file_entries:
    if e['ext'] == '.py':
        p = os.path.join(BASE_DIR, e['path'])
        try:
            py_compile.compile(p, doraise=True)
        except Exception as ex:
            syntax_errors.append({'path': e['path'], 'error': str(ex)})

# Orphan detection: a file is orphan if it is not referenced by any other file and not in critical folders.
referenced = set()
for target, refs in references.items():
    for r in refs:
        referenced.add(r)

# Files considered important (templates, assets, scripts, app.py, index.html, Procfile)
important_prefixes = ('templates/', 'assets/', 'scripts/', 'tools/', 'tests/', 'Procfile')
important_files = set([p for p in paths if p.startswith(important_prefixes) or p in ('app.py', 'index.html', 'requirements.txt', 'README.md')])

orphans = []
for p in paths:
    if p in important_files:
        continue
    if p not in referenced:
        orphans.append(p)

manifest = {
    'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    'base_dir': BASE_DIR,
    'summary': {
        'total_files': len(paths),
        'total_size': sum(e['size'] for e in file_entries),
        'by_ext': {},
    },
    'files': file_entries,
    'duplicates_by_sha': duplicates,
    'name_duplicates': {k:v for k,v in name_map.items() if len(v)>1},
    'references': {k:v for k,v in references.items() if v},
    'template_includes': template_includes,
    'secret_hits': secret_hits,
    'conflicts': conflicts,
    'syntax_errors': syntax_errors,
    'orphans': orphans,
}

# by ext summary
by_ext = {}
for e in file_entries:
    ext = e['ext'] or '(none)'
    by_ext[ext] = by_ext.get(ext, 0) + 1
manifest['summary']['by_ext'] = by_ext

with open(OUT_PATH, 'w', encoding='utf-8') as f:
    json.dump(manifest, f, indent=2)

print(f"Wrote {OUT_PATH} — files: {len(paths)}, duplicates groups: {len(duplicates)}, orphans: {len(orphans)}, secret_hits: {len(secret_hits)}, syntax_errors: {len(syntax_errors)}")
