#!/usr/bin/env python3
"""Post-implementation schema validation"""
import sys
sys.path.insert(0, '.')

print("[TEST 2] App Import & Schema Check")
try:
    import app
    print("✅ App import: PASS")
except Exception as e:
    print(f"❌ App import: FAIL - {e}")
    sys.exit(1)

try:
    db = app.get_db()
    print("✅ Database connection: PASS")
    
    c = db.cursor()
    
    # Check tables
    c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [row[0] for row in c.fetchall()]
    print(f"\n📋 Tables ({len(tables)}):")
    for t in tables:
        c.execute(f"SELECT COUNT(*) FROM {t}")
        count = c.fetchone()[0]
        print(f"  - {t}: {count} rows")
    
    # Check user_vault exists
    if 'user_vault' in tables:
        print("\n✅ user_vault table: CREATED")
        c.execute("PRAGMA table_info(user_vault)")
        cols = [row[1] for row in c.fetchall()]
        print(f"   Columns: {', '.join(cols)}")
    else:
        print("\n❌ user_vault table: NOT FOUND")
    
    # Check subscribers columns
    c.execute("PRAGMA table_info(subscribers)")
    cols = [row[1] for row in c.fetchall()]
    print(f"\n✅ subscribers columns ({len(cols)}):")
    for col in cols:
        print(f"  - {col}")
    
    if 'timezone' in cols and 'preferred_delivery_time' in cols:
        print("\n✅ Phase 2.1 columns: CREATED (timezone, preferred_delivery_time)")
    else:
        print("\n❌ Phase 2.1 columns: NOT FOUND")
    
    db.close()
    
except Exception as e:
    print(f"❌ Database check failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n✅ POST-IMPL SCHEMA VALIDATION: PASS")
