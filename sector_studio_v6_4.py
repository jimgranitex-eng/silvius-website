# ==========================================
# ISOLATED SECTOR: CONTENT STUDIO v6.4
# STATUS: ACTIVE (Curation + Recon Enabled)
# ==========================================
from flask import jsonify, request


def _row_get(row, key, index, default=None):
    try:
        if hasattr(row, 'keys'):
            return row[key]
    except Exception:
        pass
    try:
        return row[index]
    except Exception:
        return default


def mount_studio_sector_v6_4(app, get_db_connection, require_admin_key, smart_router_func, recon_audit_func):

    @app.route('/api/admin/reset-test-account', methods=['POST', 'OPTIONS'])
    @require_admin_key
    def reset_test_account_v6_4():
        """Reset the dedicated test mailbox state used by the admin dashboard control."""
        payload = request.get_json(silent=True) or {}
        requested_email = str(payload.get('email') or 'uubjin@gmail.com').strip().lower()
        allowed_email = 'uubjin@gmail.com'
        if requested_email != allowed_email:
            return jsonify({
                'ok': False,
                'error': 'forbidden_email',
                'message': f'Only {allowed_email} can be reset via this control.'
            }), 400

        conn = get_db_connection()
        deleted_delivery_logs = 0
        deleted_delivery_log = 0
        removed_subscribers = 0
        try:
            try:
                cur = conn.execute(
                    'DELETE FROM delivery_logs WHERE LOWER(COALESCE(email, "")) = ? OR LOWER(COALESCE(target_email, "")) = ?',
                    (allowed_email, allowed_email),
                )
                deleted_delivery_logs = int(cur.rowcount or 0)
            except Exception:
                deleted_delivery_logs = 0

            try:
                cur = conn.execute('DELETE FROM delivery_log WHERE LOWER(COALESCE(email, "")) = ?', (allowed_email,))
                deleted_delivery_log = int(cur.rowcount or 0)
            except Exception:
                deleted_delivery_log = 0

            try:
                cur = conn.execute('DELETE FROM subscribers WHERE LOWER(COALESCE(email, "")) = ?', (allowed_email,))
                removed_subscribers = int(cur.rowcount or 0)
            except Exception:
                removed_subscribers = 0

            conn.commit()
        finally:
            conn.close()

        return jsonify({
            'ok': True,
            'email': allowed_email,
            'deleted_delivery_logs': deleted_delivery_logs,
            'deleted_delivery_log': deleted_delivery_log,
            'removed_subscribers': removed_subscribers,
            'message': (
                f'Reset completed for {allowed_email}. '
                f'delivery_logs={deleted_delivery_logs}, '
                f'delivery_log={deleted_delivery_log}, '
                f'subscribers={removed_subscribers}.'
            ),
        }), 200

    @app.route('/api/admin/studio/recon/v6.4/<topic>', methods=['GET'])
    @require_admin_key
    def studio_recon_v6_4(topic):
        # Returns raw dossier text for manual audit before generation
        raw_dossier = recon_audit_func(topic)
        return jsonify({"topic": topic, "raw_dossier": raw_dossier})

    @app.route('/api/admin/studio/list/v6.4', methods=['GET'])
    @require_admin_key
    def studio_list_v6_4():
        conn = get_db_connection()
        try:
            items = conn.execute(
                'SELECT id, niche_topic, is_used, created_at FROM content_reservoir ORDER BY created_at DESC'
            ).fetchall()
            return jsonify([
                {
                    "id": _row_get(i, 'id', 0),
                    "topic": _row_get(i, 'niche_topic', 1, ''),
                    "is_used": int(_row_get(i, 'is_used', 2, 0) or 0),
                    "date": _row_get(i, 'created_at', 3, ''),
                }
                for i in items
            ])
        finally:
            conn.close()

    @app.route('/api/admin/studio/item/v6.4/<int:item_id>', methods=['GET'])
    @require_admin_key
    def studio_get_item_v6_4(item_id):
        conn = get_db_connection()
        try:
            item = conn.execute('SELECT * FROM content_reservoir WHERE id = ?', (item_id,)).fetchone()
            if not item:
                return jsonify({"error": "Not found"}), 404
            return jsonify({
                "id": int(_row_get(item, 'id', 0, 0) or 0),
                "topic": _row_get(item, 'niche_topic', 1, ''),
                "html": _row_get(item, 'finished_newsletter', 2, '') or '',
                "is_used": int(_row_get(item, 'is_used', 3, 0) or 0),
                "date": _row_get(item, 'created_at', 4, ''),
            })
        finally:
            conn.close()

    @app.route('/api/admin/studio/item/v6.4/<int:item_id>/edit', methods=['POST'])
    @require_admin_key
    def studio_edit_item_v6_4(item_id):
        payload = request.get_json(silent=True) or {}
        new_html = payload.get('html')
        if new_html is None:
            return jsonify({"error": "no_html_provided"}), 400
        conn = get_db_connection()
        try:
            conn.execute('UPDATE content_reservoir SET finished_newsletter = ? WHERE id = ?', (new_html, item_id))
            conn.commit()
            return jsonify({"status": "success"})
        finally:
            conn.close()

    @app.route('/api/admin/studio/v6.4/generate', methods=['POST'])
    @require_admin_key
    def studio_generate_v6_4():
        topic = (request.get_json(silent=True) or {}).get('topic', 'lifestyle')
        # Route through the Smart Router logic (structured curation mode)
        articles = smart_router_func(topic, structured=True) or []
        if not articles:
            return jsonify({"status": "error", "message": "no_articles_generated"}), 500

        full_newsletter_html = "<h1 style='text-align:center; color:#38bdf8;'>Your VIP Briefing</h1>"
        for art in articles:
            try:
                full_newsletter_html += art.get('html', '')
            except Exception:
                continue

        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
                (topic, full_newsletter_html),
            )
            conn.commit()
        finally:
            conn.close()

        return jsonify({"status": "curation_complete", "topic": topic})
