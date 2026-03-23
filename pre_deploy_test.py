# pre_deploy_test.py — Run with: python pre_deploy_test.py
import os
import sys
import traceback

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

print("=== SILVIUS EMPIRE PRE-DEPLOY SAFETY CHECK ===")

try:
    import py_compile
    py_compile.compile("app.py", doraise=True)
    print("✅ Syntax check: PASS")
except Exception as e:
    print("❌ Syntax Error:", e)
    sys.exit(1)

try:
    import app
    print("✅ Full import test: PASS (app loaded cleanly)")
except Exception as e:
    print("❌ Import failed (this would crash Render):")
    print(traceback.format_exc())
    sys.exit(1)

print("✅ ALL TESTS PASSED — Safe to git push + deploy!")
