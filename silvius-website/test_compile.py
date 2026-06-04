#!/usr/bin/env python
"""Pytest-friendly compile check for app.py.

This module exposes a pytest test that ensures `app.py` parses to an AST.
It no longer calls sys.exit on import so pytest can collect tests safely.
"""
import ast
import os


def test_app_compiles():
    repo_root = os.path.abspath(os.path.dirname(__file__) or '.')
    app_path = os.path.join(repo_root, 'app.py')
    with open(app_path, 'r', encoding='utf-8') as fh:
        code = fh.read()
    # Will raise SyntaxError on failure which pytest will report
    ast.parse(code)


if __name__ == '__main__':
    # Allow running this file directly for quick CLI checks
    repo_root = os.path.abspath(os.path.dirname(__file__) or '.')
    app_path = os.path.join(repo_root, 'app.py')
    try:
        with open(app_path, 'r', encoding='utf-8') as fh:
            code = fh.read()
        ast.parse(code)
        print('COMPILE_OK')
        raise SystemExit(0)
    except SyntaxError as e:
        print(f"SyntaxError at line {e.lineno}: {e.msg}")
        print(f"Text: {e.text}")
        raise SystemExit(1)
    except Exception as e:
        print(f"Error: {e}")
        raise SystemExit(1)
