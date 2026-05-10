#!/usr/bin/env python3
"""Pre-implementation database schema audit."""
import sqlite3
import sys

db_path = 'empire_customers.db'

try:
    db = sqlite3.connect(db_path)
    c = db.cursor()
    
    # Get all tables
    c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [row[0] for row in c.fetchall()]
    
    print(f"\n[TEST 2] Database Schema (Pre-Implementation)")
    print(f"Database: {db_path}")
    print(f"Total tables: {len(tables)}\n")
    
    # Check subscribers table specifically
    if 'subscribers' in tables:
        c.execute("PRAGMA table_info(subscribers)")
        cols = c.fetchall()
        print("✅ subscribers table:")
        print(f"   Columns ({len(cols)}):")
        for col in cols:
            col_name, col_type, notnull, default, pk = col
            print(f"      - {col_name} ({col_type})")
        
        # Check for new columns
        col_names = [col[0] for col in cols]
        has_timezone = 'timezone' in col_names
        has_pref_time = 'preferred_delivery_time' in col_names
        
        print(f"   ⚠️ Has 'timezone' column: {has_timezone}")
        print(f"   ⚠️ Has 'preferred_delivery_time' column: {has_pref_time}")
    
    # Check for user_vault table
    if 'user_vault' in tables:
        c.execute("PRAGMA table_info(user_vault)")
        cols = c.fetchall()
        print("\n✅ user_vault table EXISTS:")
        print(f"   Columns ({len(cols)}):")
        for col in cols:
            col_name, col_type, notnull, default, pk = col
            print(f"      - {col_name} ({col_type})")
    else:
        print("\n❌ user_vault table does NOT exist (will be created)")
    
    # Count rows
    c.execute("SELECT COUNT(*) FROM subscribers")
    sub_count = c.fetchone()[0]
    print(f"\n   Subscriber rows: {sub_count}")
    
    db.close()
    print("\n✅ Database schema audit complete")
    
except Exception as e:
    print(f"\n❌ Database check failed: {e}", file=sys.stderr)
    sys.exit(1)
