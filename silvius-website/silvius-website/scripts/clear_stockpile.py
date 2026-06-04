import sys, os
sys.path.insert(0, os.getcwd())
from app import engine, text

def count_banked():
    with engine.connect() as conn:
        try:
            row = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE (is_used = 0 OR is_used IS NULL) OR (finished_newsletter IS NULL OR finished_newsletter = '')")).fetchone()
            return int(row[0]) if row else 0
        except Exception:
            # Fallback: try simpler column name variants
            try:
                row = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0 OR is_used IS NULL")).fetchone()
                return int(row[0]) if row else 0
            except Exception as e:
                print('ERROR:', e)
                return -1


def clear_banked():
    with engine.begin() as conn:
        try:
            res = conn.execute(text("DELETE FROM content_reservoir WHERE (is_used = 0 OR is_used IS NULL) OR (finished_newsletter IS NULL OR finished_newsletter = '')"))
            return res.rowcount
        except Exception as e:
            print('ERROR during delete:', e)
            return -1

if __name__ == '__main__':
    mode = sys.argv[1].lower() if len(sys.argv) > 1 else 'count'
    if mode == 'count':
        c = count_banked()
        print(c)
    elif mode == 'clear':
        n = clear_banked()
        print(n)
    else:
        print('usage: clear_stockpile.py [count|clear]')
