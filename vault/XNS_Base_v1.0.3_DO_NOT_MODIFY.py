from flask import Flask, request, send_from_directory, jsonify, abort
import os
import threading
import time
import json
from datetime import datetime

app = Flask(__name__, static_folder='')

# --- Audit & Admin helpers -------------------------------------------------
AUDIT_LOG = os.path.join(os.path.dirname(__file__), 'agent_audit.log')
MASTER_POWER_FILE = os.path.join(os.path.dirname(__file__), 'master_power.json')

def _admin_key_ok():
    key = os.environ.get('ADMIN_API_KEY')
    if not key:
        return True
    header = request.headers.get('X-ADMIN-KEY') or request.args.get('admin_key')
    return header == key

def log_agent_action(agent_id, action, details=None):
    entry = {
        'ts': datetime.utcnow().isoformat() + 'Z',
        'agent': agent_id,
        'action': action,
        'details': details or {}
    }
    try:
        if 'db' in globals() and hasattr(db, 'session'):
            try:
                db.session.execute("""
                    INSERT INTO agent_audit (ts, agent_id, action, details)
                    VALUES (CURRENT_TIMESTAMP, :agent, :action, :details)
                """, {
                    'agent': agent_id,
                    'action': action,
                    'details': json.dumps(entry['details'])
                })
                db.session.commit()
                return
            except Exception:
                pass
        # fallback to file append
        with open(AUDIT_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except Exception:
        pass

def read_audit_tail(limit=200):
    if os.path.exists(AUDIT_LOG):
        try:
            with open(AUDIT_LOG, 'r', encoding='utf-8') as f:
                lines = f.readlines()[-limit:]
                return [json.loads(l) for l in lines if l.strip()]
        except Exception:
            return []
    # try DB
    try:
        if 'db' in globals() and hasattr(db, 'session'):
            rows = db.session.execute("SELECT ts, agent_id, action, details FROM agent_audit ORDER BY ts DESC LIMIT :l", {'l': limit}).fetchall()
            out = []
            for r in rows:
                out.append({'ts': str(r[0]), 'agent': r[1], 'action': r[2], 'details': json.loads(r[3]) if r[3] else {}})
            return out
    except Exception:
        pass
    return []

def get_master_power():
    try:
        if os.path.exists(MASTER_POWER_FILE):
            with open(MASTER_POWER_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {'enabled': False, 'updated': None}

def set_master_power(enabled, by='unknown'):
    payload = {'enabled': bool(enabled), 'updated': datetime.utcnow().isoformat() + 'Z', 'by': by}
    try:
        with open(MASTER_POWER_FILE, 'w', encoding='utf-8') as f:
            json.dump(payload, f)
    except Exception:
        pass
    return payload

# Admin endpoints
@app.route('/api/admin/audit')
def api_admin_audit():
    if not _admin_key_ok():
        return jsonify({'error': 'unauthorized'}), 403
    limit = int(request.args.get('limit', 200))
    return jsonify({'entries': read_audit_tail(limit)})

@app.route('/api/admin/ai-errors')
def api_admin_ai_errors():
    if not _admin_key_ok():
        return jsonify({'error': 'unauthorized'}), 403
    path = os.path.join(os.path.dirname(__file__), 'ai_errors.log')
    if not os.path.exists(path):
        return jsonify({'errors': []})
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()[-200:]
            return jsonify({'errors': [l.strip() for l in lines if l.strip()]})
    except Exception:
        return jsonify({'errors': []})

@app.route('/api/master/power', methods=['GET','POST'])
def api_master_power():
    if request.method == 'GET':
        return jsonify(get_master_power())
    if not _admin_key_ok():
        return jsonify({'error': 'unauthorized'}), 403
    data = request.get_json(silent=True) or {}
    enabled = data.get('enabled')
    by = data.get('by') or 'admin'
    if enabled is None:
        return jsonify({'error': 'missing enabled field'}), 400
    payload = set_master_power(bool(enabled), by=by)
    log_agent_action(by, 'master_power_set', {'enabled': payload['enabled']})
    return jsonify(payload)

if __name__ == '__main__':
    app.run(debug=True, port=5000)
