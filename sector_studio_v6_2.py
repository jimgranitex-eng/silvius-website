# ==========================================
# ISOLATED SECTOR: CONTENT STUDIO API v6.2
# STATUS: ACTIVE (Auth Hardened)
# ==========================================
from flask import jsonify, request


def mount_studio_sector_v6_2(app, get_db_connection_func, require_admin_key_decorator, seed_reservoir_if_empty_func):
    """
    Mounts an isolated v6.2 Studio API set of routes.
    This sector accepts an injected DB getter, auth decorator, and the
    seed_reservoir helper function so it remains isolated and testable.
    """

    @app.route('/api/admin/studio/list/v6.2', methods=['GET'])
    @require_admin_key_decorator
    def studio_list_v6_2():
        try:
            conn = get_db_connection_func()
            items = conn.execute('SELECT id, niche_topic, is_used, created_at FROM content_reservoir ORDER BY created_at DESC').fetchall()
            conn.close()
            result = []
            for item in items:
                try:
                    # Support sqlite3.Row and tuple rows
                    if hasattr(item, 'keys'):
                        iid = item['id']
                        topic = item['niche_topic']
                        is_used = int(item['is_used']) if item['is_used'] is not None else 0
                        created = item['created_at']
                    else:
                        iid = item[0]
                        topic = item[1]
                        is_used = int(item[2]) if item[2] is not None else 0
                        created = item[3]
                except Exception:
                    # Fallback mapping
                    iid = item[0] if len(item) > 0 else None
                    topic = item[1] if len(item) > 1 else ''
                    is_used = int(item[2]) if len(item) > 2 and item[2] is not None else 0
                    created = item[3] if len(item) > 3 else ''
                result.append({"id": iid, "topic": topic, "is_used": is_used, "date": created})
            return jsonify(result)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/admin/studio/item/v6.2/<int:item_id>', methods=['GET'])
    @require_admin_key_decorator
    def studio_get_item_v6_2(item_id):
        conn = get_db_connection_func()
        item = conn.execute('SELECT * FROM content_reservoir WHERE id = ?', (item_id,)).fetchone()
        conn.close()
        if not item:
            return jsonify({"error": "Not found"}), 404
        try:
            html_val = item['finished_newsletter']
            topic_val = item['niche_topic']
            is_used_val = int(item['is_used']) if item['is_used'] is not None else 0
            id_val = int(item['id'])
        except Exception:
            id_val = int(item[0])
            topic_val = item[1]
            html_val = item[2]
            is_used_val = int(item[3]) if item[3] is not None else 0
        return jsonify({"id": id_val, "topic": topic_val, "html": html_val or '', "is_used": is_used_val})

    @app.route('/api/admin/studio/item/v6.2/<int:item_id>/edit', methods=['POST'])
    @require_admin_key_decorator
    def studio_edit_item_v6_2(item_id):
        new_html = request.json.get('html') if request.is_json else request.form.get('html')
        if new_html is None:
            return jsonify({"error": "no_html_provided"}), 400
        conn = get_db_connection_func()
        conn.execute('UPDATE content_reservoir SET finished_newsletter = ? WHERE id = ?', (new_html, item_id))
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})

    # Support multiple URL shapes for compatibility with different frontends
    @app.route('/api/admin/studio/v6.2/generate', methods=['POST'])
    @app.route('/api/admin/studio/generate/v6.2', methods=['POST'])
    @app.route('/api/admin/studio/generate', methods=['POST'])
    @require_admin_key_decorator
    def studio_generate_v6_2():
        # Backwards compatibility: accept both /generate and /generate/v6.2
        try:
            data = request.get_json(silent=True) or {}
            topic = data.get('topic', request.args.get('topic', 'home renovation'))
        except Exception:
            topic = request.args.get('topic', 'home renovation')

        try:
            seed_reservoir_if_empty_func(topic)
            return jsonify({"status": "success", "message": f"Generated content for {topic}"})
        except Exception as e:
            return jsonify({"status": "error", "message": str(e)}), 500
