import sqlite3
import os
import json
import sys

def find_db():
    candidates = [
        os.environ.get('SILVIUS_DB_PATH'),
        os.environ.get('DB_PATH'),
        os.path.join(os.getcwd(), 'silvius_data.db'),
        r'C:\\Users\\ssjin\\silvius-mainfix\\silvius_data.db',
        r'.\\silvius_data.db'
    ]
    for c in candidates:
        if not c:
            continue
        try:
            if os.path.exists(c):
                return os.path.abspath(c)
        except Exception:
            pass
    return None

DB = find_db()
if not DB:
    print(json.dumps({'error': 'db_not_found', 'candidates': ['SILVIUS_DB_PATH','DB_PATH','./silvius_data.db','C:\\\\Users\\\\ssjin\\\\silvius-mainfix\\\\silvius_data.db']}))
    sys.exit(2)

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

out = {'db_path': DB}
try:
    cur.execute('SELECT COUNT(*) AS cnt FROM content_reservoir')
    out['reservoir_total'] = cur.fetchone()['cnt']
except Exception as e:
    out['reservoir_total_error'] = str(e)

try:
    cur.execute("SELECT COUNT(*) AS cnt FROM content_reservoir WHERE COALESCE(is_used,0)=0")
    out['reservoir_unused'] = cur.fetchone()['cnt']
except Exception as e:
    out['reservoir_unused_error'] = str(e)

try:
    cur.execute("SELECT COALESCE(niche_topic,'General Intelligence') AS topic, COUNT(*) AS total, SUM(CASE WHEN COALESCE(is_used,0)=0 THEN 1 ELSE 0 END) AS unused, SUM(CASE WHEN LOWER(COALESCE(finished_newsletter,'')) LIKE '%curated synthesis%' AND COALESCE(is_used,0)=0 THEN 1 ELSE 0 END) AS curated_unused, MAX(created_at) AS last_generated FROM content_reservoir GROUP BY topic ORDER BY total DESC")
    rows = cur.fetchall()
    out['per_topic'] = []
    for r in rows:
        out['per_topic'].append({
            'topic': r['topic'],
            'total': r['total'],
            'unused': r['unused'],
            'curated_unused': r['curated_unused'],
            'last_generated': r['last_generated'],
        })
except Exception as e:
    out['per_topic_error'] = str(e)

# Distinct niche_topic values
try:
    cur.execute("SELECT DISTINCT COALESCE(niche_topic,'') AS niche FROM content_reservoir ORDER BY niche")
    out['distinct_niche_topics'] = [r['niche'] for r in cur.fetchall()]
except Exception as e:
    out['distinct_niche_topics_error'] = str(e)

# Per-topic availability details (unused vs deliverable)
try:
    out['topic_availability'] = {}
    cur.execute("SELECT DISTINCT COALESCE(niche_topic,'') AS niche FROM content_reservoir")
    niches = [r['niche'] for r in cur.fetchall()]
    for n in niches:
        cur.execute("SELECT COUNT(*) AS cnt FROM content_reservoir WHERE COALESCE(niche_topic,'') = ? AND COALESCE(is_used,0)=0", (n,))
        total_unused = cur.fetchone()['cnt']
        cur.execute("SELECT COUNT(*) AS cnt FROM content_reservoir WHERE COALESCE(niche_topic,'') = ? AND COALESCE(is_used,0)=0 AND LOWER(COALESCE(finished_newsletter,'')) NOT LIKE '%awaiting fresh intelligence feeds.%'", (n,))
        deliverable_unused = cur.fetchone()['cnt']
        out['topic_availability'][n] = {'unused': total_unused, 'deliverable_unused': deliverable_unused}
except Exception as e:
    out['topic_availability_error'] = str(e)

try:
    cur.execute("SELECT COUNT(*) AS cnt FROM legal_reviews WHERE auto_approved=1 AND status='approved'")
    out['legal_auto_approved_total'] = cur.fetchone()['cnt']
    cur.execute("SELECT topic, COUNT(*) AS cnt FROM legal_reviews WHERE auto_approved=1 AND status='approved' GROUP BY topic ORDER BY cnt DESC")
    out['legal_auto_approved_by_topic'] = [{ 'topic': row['topic'], 'count': row['cnt'] } for row in cur.fetchall()]
except Exception as e:
    out['legal_reviews_error'] = str(e)

# Inspect recent reservoir rows for Food topic
try:
    cur.execute("SELECT id, niche_topic, is_used, substr(finished_newsletter,1,300) AS snippet, created_at FROM content_reservoir WHERE LOWER(COALESCE(niche_topic,'')) LIKE '%food%' ORDER BY id DESC LIMIT 20")
    out['recent_food_rows'] = []
    for r in cur.fetchall():
        out['recent_food_rows'].append({
            'id': r['id'], 'topic': r['niche_topic'], 'is_used': r['is_used'], 'created_at': r['created_at'], 'snippet': (r['snippet'] or '')[:300]
        })
except Exception as e:
    out['recent_food_error'] = str(e)

# Inspect legal reviews linked to recent food rows
try:
    cur.execute("SELECT lr.id, lr.article_id, lr.topic, lr.status, lr.auto_approved, lr.checked_at, lr.approved_at FROM legal_reviews lr JOIN content_reservoir cr ON cr.id = lr.article_id WHERE LOWER(COALESCE(cr.niche_topic,'')) LIKE '%food%' ORDER BY lr.id DESC LIMIT 50")
    out['food_legal_reviews'] = []
    for r in cur.fetchall():
        out['food_legal_reviews'].append({
            'id': r['id'], 'article_id': r['article_id'], 'topic': r['topic'], 'status': r['status'], 'auto_approved': r['auto_approved'], 'checked_at': r['checked_at'], 'approved_at': r['approved_at']
        })
except Exception as e:
    out['food_legal_error'] = str(e)

# Subscribers distribution
try:
    cur.execute("SELECT COALESCE(topic_preference,'General Intelligence') AS topic, COUNT(*) AS cnt FROM subscribers GROUP BY topic ORDER BY cnt DESC")
    out['subscribers_by_topic'] = [{ 'topic': row['topic'], 'count': row['cnt'] } for row in cur.fetchall()]
except Exception as e:
    out['subscribers_error'] = str(e)

# Recent deliveries
try:
    # Get delivery_logs schema and sample rows (columns may vary across deployments)
    cur.execute("PRAGMA table_info('delivery_logs')")
    cols = [r[1] for r in cur.fetchall()]
    out['delivery_logs_columns'] = cols
    cur.execute(f"SELECT * FROM delivery_logs ORDER BY id DESC LIMIT 50")
    sample = []
    for r in cur.fetchall():
        row = { cols[i]: r[i] for i in range(len(cols)) }
        sample.append(row)
    out['recent_deliveries_sample'] = sample
    # Aggregate by topic if present
    if 'topic' in cols:
        cur.execute("SELECT topic, COUNT(*) AS cnt FROM delivery_logs GROUP BY topic ORDER BY cnt DESC LIMIT 20")
        out['delivery_counts'] = [{ 'topic': r['topic'], 'count': r['cnt'] } for r in cur.fetchall()]
    else:
        out['delivery_counts'] = []
except Exception as e:
    out['delivery_logs_error'] = str(e)

# Print JSON
# Simulate selection logic for key topics
try:
        def select_for(topic):
                t = topic
                q1 = '''
                        SELECT cr.id, cr.is_used, cr.niche_topic FROM content_reservoir cr
                        LEFT JOIN legal_reviews lr ON lr.article_id = cr.id
                        WHERE cr.niche_topic = ?
                            AND lr.status = 'approved'
                            AND LOWER(COALESCE(cr.finished_newsletter, '')) NOT LIKE '%awaiting fresh intelligence feeds.%'
                        ORDER BY
                            CASE WHEN LOWER(COALESCE(cr.finished_newsletter, '')) LIKE '%curated synthesis%' THEN 0 ELSE 1 END,
                            COALESCE(cr.is_used, 0) ASC,
                            cr.id DESC
                        LIMIT 1
                '''
                cur.execute(q1, (t,))
                r = cur.fetchone()
                if r:
                        return {'query':1, 'id': r['id'], 'is_used': r['is_used'], 'topic': r['niche_topic']}

                q2 = '''
                        SELECT cr.id, cr.is_used, cr.niche_topic FROM content_reservoir cr
                        LEFT JOIN legal_reviews lr ON lr.article_id = cr.id
                        WHERE lr.status = 'approved'
                            AND LOWER(COALESCE(cr.finished_newsletter, '')) NOT LIKE '%awaiting fresh intelligence feeds.%'
                        ORDER BY
                            CASE WHEN LOWER(COALESCE(cr.finished_newsletter, '')) LIKE '%curated synthesis%' THEN 0 ELSE 1 END,
                            COALESCE(cr.is_used, 0) ASC,
                            cr.id DESC
                        LIMIT 1
                '''
                cur.execute(q2)
                r = cur.fetchone()
                if r:
                        return {'query':2, 'id': r['id'], 'is_used': r['is_used'], 'topic': r['niche_topic']}

                cur.execute('SELECT id, is_used, niche_topic FROM content_reservoir ORDER BY id DESC LIMIT 1')
                r = cur.fetchone()
                if r:
                        return {'query':3, 'id': r['id'], 'is_used': r['is_used'], 'topic': r['niche_topic']}
                return None

        topics = ['General Intelligence', 'Travel', 'Lifestyle', 'Home Renovation', 'Food']
        out['selection_sim'] = { t: select_for(t) for t in topics }
except Exception as e:
        out['selection_sim_error'] = str(e)

print(json.dumps(out, indent=2, default=str))
conn.close()
sys.exit(0)
conn.close()
