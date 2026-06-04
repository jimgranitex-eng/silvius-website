#!/usr/bin/env python3
import sqlite3, os
DB = os.path.join(os.getcwd(), 'silvius_data.db')
if not os.path.exists(DB):
    print('DB_NOT_FOUND:', DB)
else:
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    try:
        cur.execute('SELECT finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
        row = cur.fetchone()
        html_blob = row[0] if row else ''
        has_anchor = '<a ' in html_blob.lower()
        has_svg_data = ('data:image/svg+xml' in html_blob.lower()) or ('data:image/svg+xml;utf8' in html_blob.lower())
        out = f'has_anchor: {has_anchor}\nhas_svg_data: {has_svg_data}\n\nSNIPPET:\n' + (html_blob[:2000] if html_blob else '')
        with open('c:\\Users\\ssjin\\silvius-mainfix\\scripts\\validate_result.txt','w',encoding='utf-8') as f:
            f.write(out)
        print('wrote validate_result.txt')
    except Exception as e:
        print('query failed', e)
    finally:
        try:
            cur.close()
        except:
            pass
        try:
            conn.close()
        except:
            pass
