#!/usr/bin/env python3
import sys, os, importlib, ast
repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)
try:
    mod = importlib.import_module('app')
except Exception as e:
    print('IMPORT ERROR', e)
    raise
print('MODULE FILE', getattr(mod, '__file__', None))

want = ['pump_water_tower', 'run_cloud_scout', 'resend_welcome']
print('\nMODULE NAMES CONTAINING KEYWORDS:\n', [n for n in dir(mod) if any(k in n for k in ['pump','cloud','resend'])])
for name in want:
    print('\nCHECK', name, '->', name in dir(mod))

# Parse the source file to find defs
src = open(os.path.join(repo_root, 'app.py'), 'r', encoding='utf-8', errors='ignore').read()
mod_ast = ast.parse(src)
funcs = {n.name: n for n in [x for x in mod_ast.body if isinstance(x, ast.FunctionDef)]}
for name in want:
    node = funcs.get(name)
    if node:
        start = node.lineno
        end = node.end_lineno if hasattr(node,'end_lineno') else node.lineno+20
        snippet = '\n'.join(src.splitlines()[start-1:end])
        print(f'FOUND source {name} at lines {start}-{end}:')
        print(snippet[:1000])
    else:
        print('Source for', name, 'not found in app.py AST')
