#!/usr/bin/env python3
"""Quick syntax check for app.py"""
import py_compile
import sys

try:
    py_compile.compile(r'C:\Users\ssjin\silvius-mainfix\app.py', doraise=True)
    print("✅ Syntax Check PASSED - app.py is valid Python")
    sys.exit(0)
except py_compile.PyCompileError as e:
    print(f"❌ Syntax Error in app.py:\n{e}")
    sys.exit(1)
