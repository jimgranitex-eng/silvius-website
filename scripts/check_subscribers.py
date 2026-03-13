import sqlite3
import json

def main():
    conn = sqlite3.connect('empire_customers.db')
    cur = conn.cursor()
    cur.execute("SELECT email, plan, join_date FROM subscribers ORDER BY id DESC LIMIT 500")
    rows = cur.fetchall()
    print(json.dumps({'count': len(rows), 'rows': rows}, indent=2))
    conn.close()

if __name__ == '__main__':
    main()
