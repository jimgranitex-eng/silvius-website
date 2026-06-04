#!/usr/bin/env python3
"""
Simple deduplicator: remove later duplicate top-level function definitions from app.py
Keeps the first definition for each function name and deletes subsequent ones (including their decorator lines).
"""
import ast
import sys
from pathlib import Path
import os

# Allow passing the target file as an argument for robustness in different shells/environments
if len(sys.argv) > 1:
    target = Path(sys.argv[1])
else:
    # fallback: assume app.py is in the repository root (one level up from scripts/)
    target = Path(__file__).resolve().parents[0] / 'app.py'

if not target.exists():
    print(f'Error: target file not found: {target}')
    sys.exit(2)

src = target.read_text(encoding='utf-8')

try:
    tree = ast.parse(src)
except Exception as e:
    print('Failed to parse app.py:', e)
    sys.exit(2)

# Collect top-level function defs with start/end lineno (decorators included)
funcs = []
for node in tree.body:
    if isinstance(node, ast.FunctionDef):
        start = getattr(node, 'lineno', None)
        end = getattr(node, 'end_lineno', None)
        if start is None:
            continue
        if end is None:
            # best-effort: find end by scanning for next top-level node lineno
            end = start
            for other in tree.body:
                if getattr(other, 'lineno', 0) > start:
                    end = getattr(other, 'lineno', start) - 1
                    break
            else:
                end = len(src.splitlines())
        funcs.append((node.name, start, end))

# Determine duplicates (keep first occurrence)
seen = set()
remove_ranges = []
for name, start, end in funcs:
    if name in seen:
        remove_ranges.append((start, end, name))
    else:
        seen.add(name)

if not remove_ranges:
    print('No duplicate top-level functions found. Nothing to do.')
    sys.exit(0)

# Merge overlapping ranges and sort by descending start
remove_ranges_sorted = sorted(remove_ranges, key=lambda x: x[0], reverse=True)
lines = src.splitlines()
removed_names = []
for start, end, name in remove_ranges_sorted:
    # Defensive bounds
    si = max(0, start - 1)
    ei = min(len(lines), end)
    # Remove decorator lines above if present (lines starting with @ and directly above start)
    while si - 1 >= 0 and lines[si - 1].lstrip().startswith('@'):
        si -= 1
    # Record removed slice
    removed_slice = lines[si:ei]
    print(f'Removing duplicate function {name} (lines {si+1}-{ei})')
    removed_names.append(name)
    del lines[si:ei]

new_src = '\n'.join(lines) + '\n'
# Backup original
bak = target.with_suffix('.py.bak')
print(f'Writing backup to: {bak}')
bak.write_text(src, encoding='utf-8')
print('Writing cleaned app.py')
target.write_text(new_src, encoding='utf-8')
print('Done. Removed duplicates:', removed_names)
print('Please run a python -m py_compile app.py to validate.')
