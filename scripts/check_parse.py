#!/usr/bin/env python3
"""Simple syntax checker for app.py — exits non-zero on parse errors."""
import py_compile
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / 'app.py'

def main():
    if not TARGET.exists():
        print(f"app.py not found at: {TARGET}")
        return 2
    try:
        py_compile.compile(str(TARGET), doraise=True)
        print("Syntax OK: app.py parsed successfully.")
        return 0
    except py_compile.PyCompileError as e:
        print("Syntax ERROR in app.py:")
        print(e)
        return 1

if __name__ == '__main__':
    sys.exit(main())
import ast, sys
try:
    with open('app.py', 'r', encoding='utf-8') as f:
        src = f.read()
    ast.parse(src)
    print('PARSE_OK')
except Exception as e:
    print('PARSE_ERR', repr(e))
    sys.exit(2)
