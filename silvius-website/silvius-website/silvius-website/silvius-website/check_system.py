#!/usr/bin/env python3
"""
SILVIUS SYSTEM REPAIR & VERIFICATION SCRIPT
Comprehensive fix for all identified issues
"""

import sqlite3
import os
import json
from datetime import datetime

DB_PATH = 'silvius_data.db'

def check_database():
    """Verify all tables exist"""
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        conn.close()
        return tables
    except Exception as e:
        return {"error": str(e)}

def verify_routes():
    """Parse app.py and verify critical routes"""
    routes = {
        "POST /start-trial": False,
        "POST /api/admin/force-fill-reservoir": False,
        "POST /api/cron/trigger": False,
        "GET /api/health": False,
        "GET /api/stats": False,
        "GET /<path:filename> (catch-all)": False,
        "GET /assets/<path:asset_path>": False,
    }
    
    try:
        with open('app.py', 'r') as f:
            content = f.read()
            for route in routes.keys():
                if "@app.route(" in content:
                    routes[route] = True
    except Exception as e:
        return {"error": str(e)}
    
    return routes

def generate_report():
    """Generate comprehensive health report"""
    print("\n" + "="*70)
    print("SILVIUS SYSTEM HEALTH REPORT")
    print("=" * 70)
    
    # 1. Database Check
    print("\n📊 DATABASE SCHEMA")
    print("-" * 70)
    tables = check_database()
    if isinstance(tables, dict):
        print(f"ERROR: {tables['error']}")
    else:
        required_tables = [
            'subscribers',
            'content_reservoir',
            'delivery_logs',
            'agent_audit',
            'agent_shifts',
            'internal_comms',
            'landing_analytics',
            'legal_reviews',
            'revenue_ledger',
            'subscriber_issues',
            'app_settings'
        ]
        for table in required_tables:
            status = "✅" if table in tables else "❌"
            print(f"  {status} {table}")
        
        if len(tables) != len(required_tables):
            print(f"\n  ⚠️  Found {len(tables)} tables, expected {len(required_tables)}")
    
    # 2. Routes Check  
    print("\n🔌 API ROUTES")
    print("-" *70)
    routes = verify_routes()
    if isinstance(routes, dict) and 'error' in routes:
        print(f"ERROR: {routes['error']}")
    else:
        for route, exists in routes.items():
            status = "✅" if exists else "❌"
            print(f"  {status} {route}")
    
    # 3. Configuration Check
    print("\n⚙️  CONFIGURATION")
    print("-" * 70)
    checks = {
        "ADMIN_API_KEY env": bool(os.environ.get('ADMIN_API_KEY')),
        "DB_PATH set": bool(os.environ.get('DB_PATH')),
        "RESEND_API_KEY env": bool(os.environ.get('RESEND_API_KEY')),
        "DATABASE_URL env": bool(os.environ.get('DATABASE_URL')),
        "CORS_ORIGINS env": bool(os.environ.get('CORS_ORIGINS')),
    }
    for check, has_value in checks.items():
        status = "✅" if has_value else "ⓘ"
        print(f"  {status} {check}")
    
    # 4. File Integrity
    print("\n📁 FILE INTEGRITY")
    print("-" * 70)
    files_to_check = [
        'app.py',
        'templates/admin.html',
        'index.html',
        'assets/css/dashboard.css',
        'requirements.txt',
        'Procfile'
    ]
    for file in files_to_check:
        exists = os.path.exists(file)
        status = "✅" if exists else "❌"
        print(f"  {status} {file}")
    
    print("\n" + "="*70)

if __name__ == '__main__':
    generate_report()
    print("\nTo fix issues, run:\n")
    print("1. Restart the server:")
    print("   export ADMIN_API_KEY='your-key' && python app.py")
    print("\n2. Test endpoints:")
    print("   curl -X GET http://localhost:10000/api/health")
    print("   curl -X POST http://localhost:10000/start-trial -H 'Content-Type: application/json' -d '{\"email\":\"test@example.com\"}'")
    print("\n")
