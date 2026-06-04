# ==========================================
# ISOLATED SECTOR: CONTENT STUDIO API v6.1
# STATUS: ACTIVE
# ==========================================
from flask import jsonify, request
import os


def mount_studio_sector(app, get_db_connection_func, require_admin_key_decorator):
    """
    Mounts the v6.1 Studio API routes to the main Flask app.
    Passes in the DB connection and Auth decorator to maintain isolation.
    """

    @app.route('/api/admin/studio/list/v6.1', methods=['GET'], endpoint='sector_v61_studio_list')
    @require_admin_key_decorator
    def studio_list_v6_1():
        try:
            conn = get_db_connection_func()
            items = conn.execute('SELECT id, niche_topic, is_used, created_at FROM content_reservoir ORDER BY created_at DESC').fetchall()
            conn.close()
            return jsonify([{"id": item[0] if isinstance(item, tuple) else item['id'], "topic": item[1] if isinstance(item, tuple) else item['niche_topic'], "is_used": int(item[2] if isinstance(item, tuple) else item['is_used']), "date": item[3] if isinstance(item, tuple) else item['created_at']} for item in items])
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/admin/studio/item/v6.1/<int:item_id>', methods=['GET'], endpoint='sector_v61_studio_get_item')
    @require_admin_key_decorator
    def studio_get_item_v6_1(item_id):
        conn = get_db_connection_func()
        item = conn.execute('SELECT * FROM content_reservoir WHERE id = ?', (item_id,)).fetchone()
        conn.close()
        if not item:
            return jsonify({"error": "Not found"}), 404
        # Support sqlite3.Row or tuple
        try:
            html_val = item['finished_newsletter']
            topic_val = item['niche_topic']
            is_used_val = int(item['is_used']) if item['is_used'] is not None else 0
            id_val = int(item['id'])
        except Exception:
            # Assume tuple order: id, niche_topic, finished_newsletter, is_used, created_at
            id_val = int(item[0])
            topic_val = item[1]
            html_val = item[2]
            is_used_val = int(item[3]) if item[3] is not None else 0
        return jsonify({"id": id_val, "topic": topic_val, "html": html_val or '', "is_used": is_used_val})

    @app.route('/api/admin/studio/item/v6.1/<int:item_id>/edit', methods=['POST'], endpoint='sector_v61_studio_edit_item')
    @require_admin_key_decorator
    def studio_edit_item_v6_1(item_id):
        new_html = request.json.get('html')
        if new_html is None:
            return jsonify({"error": "no_html_provided"}), 400
        conn = get_db_connection_func()
        conn.execute('UPDATE content_reservoir SET finished_newsletter = ? WHERE id = ?', (new_html, item_id))
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})
