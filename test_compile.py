#!/usr/bin/env python
import ast
import sys

try:
    with open('app.py', 'r') as f:
        code = f.read()
    ast.parse(code)
    print("COMPILE_OK")
    sys.exit(0)
except SyntaxError as e:
    print(f"SyntaxError at line {e.lineno}: {e.msg}")
    print(f"Text: {e.text}")
    sys.exit(1)
except Exception as e:
    print(f"Error: {e}")
    sys.exit(1)
