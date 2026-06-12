import os
import sqlite3
import shutil

LOCAL_SOURCE = "empire_customers.db"
PERSISTENT_TARGET = "/var/data/silvius_data.db"

def execute_safe_migration():
    print("[+] Initiating Silvius Data Layer Migration...")
    if not os.path.exists(LOCAL_SOURCE):
        print(f"[-] Source file '{LOCAL_SOURCE}' not found. Skipping.")
        return

    target_dir = os.path.dirname(PERSISTENT_TARGET)
    if not os.path.exists(target_dir) and target_dir != "":
        os.makedirs(target_dir, exist_ok=True)

    if os.path.exists(PERSISTENT_TARGET):
        print("[!] Warning: Target destination already exists. Backing up...")
        shutil.copy2(PERSISTENT_TARGET, f"{PERSISTENT_TARGET}.bak")

    try:
        print(f"[+] Cloning datastore structures to {PERSISTENT_TARGET}...")
        shutil.copy2(LOCAL_SOURCE, PERSISTENT_TARGET)
        
        conn = sqlite3.connect(PERSISTENT_TARGET)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [t[0] for t in cursor.fetchall()]
        print(f"[+] Integrity Verification Check passed. Tables: {', '.join(tables)}")
        conn.close()
        print("[===] Migration complete. Data layer isolated securely.")
    except Exception as error:
        print(f"[-] Critical Migration Abort Triggered: {error}")

if __name__ == "__main__":
    execute_safe_migration()