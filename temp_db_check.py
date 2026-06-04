import sqlite3, os  
dbpath = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or r'C:\Users\\ssjin\\silvius-website\\empire_customers.db'  
print('DBPATH=' + dbpath)  
conn = sqlite3.connect(dbpath)  
cur = conn.cursor()  
cur.execute('SELECT key, value FROM app_settings ORDER BY key')  
print('---app_settings---')  
for k, v in cur.fetchall():  
    print(str(k) + '=' + str(v))  
cur.execute('SELECT niche_topic, COUNT(*) AS cnt, SUM(COALESCE(is_used,0)) AS used FROM content_reservoir GROUP BY niche_topic')  
print('---reservoir---')  
for row in cur.fetchall():  
    print(str(row))  
conn.close() 
