<<<<<<< HEAD
# pre_deploy_test.py — Run with: python pre_deploy_test.py
import sys
import traceback
import py_compile

print("=== SILVIUS EMPIRE PRE-DEPLOY SAFETY CHECK ===")

# Test 1: Basic syntax
try:
    py_compile.compile("app.py", doraise=True)
    print("✅ Syntax check: PASS")
except Exception as e:
    print("❌ Syntax Error:", e)
    sys.exit(1)

# Test 2: Full import test (catches NameError on 'app', 'Square', 'create_engine', etc.)
try:
    import importlib
    importlib.invalidate_caches()
    mod = importlib.import_module('app')
    print("✅ Full import test: PASS (app loaded cleanly)")
    try:
        routes = list(mod.app.url_map.iter_rules())
        print(f"   Routes found: {len(routes)}")
    except Exception:
        print("   Warning: Could not enumerate routes")
except Exception:
    print("❌ Import failed (this would crash Render):")
    traceback.print_exc()
    sys.exit(1)

# Test 3: Quick Square + engine smoke test
try:
    from app import Square, engine
    status = "Loaded" if Square else "None (normal if no token)"
    print(f"✅ Square client: {status}")
    print("✅ SQLAlchemy engine: Ready")
except Exception as e:
    print("❌ Critical object missing:", e)
    sys.exit(1)

print("✅ ALL TESTS PASSED — Safe to git push + deploy!")
=======
# pre_deploy_test.py — Run with: python pre_deploy_test.py
import sys
import traceback
import py_compile

print("=== SILVIUS EMPIRE PRE-DEPLOY SAFETY CHECK ===")

# Test 1: Basic syntax
try:
    py_compile.compile("app.py", doraise=True)
    print("✅ Syntax check: PASS")
except Exception as e:
    print("❌ Syntax Error:", e)
    sys.exit(1)

# Test 2: Full import test (catches NameError on 'app', 'Square', 'create_engine', etc.)
try:
    import importlib
    importlib.invalidate_caches()
    mod = importlib.import_module('app')
    print("✅ Full import test: PASS (app loaded cleanly)")
    try:
        routes = list(mod.app.url_map.iter_rules())
        print(f"   Routes found: {len(routes)}")
    except Exception:
        print("   Warning: Could not enumerate routes")
except Exception:
    print("❌ Import failed (this would crash Render):")
    traceback.print_exc()
    sys.exit(1)

# Test 3: Quick Square + engine smoke test
try:
    from app import Square, engine
    status = "Loaded" if Square else "None (normal if no token)"
    print(f"✅ Square client: {status}")
    print("✅ SQLAlchemy engine: Ready")
except Exception as e:
    print("❌ Critical object missing:", e)
    sys.exit(1)

print("✅ ALL TESTS PASSED — Safe to git push + deploy!")
>>>>>>> c1e16cc (Fix #11: Render-safe engine (remove invalid pool args) and clean duplicate imports)
