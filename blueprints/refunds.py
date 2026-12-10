"""
Blueprint: refunds — the Owner's Refund Queue dashboard
(James's rulings 2026-12-07 17:03 ET · 2026-12-10 01:56 ET).

House-side only, behind the house admin key. James never logs into
Square and never clicks refunds one-by-one: this page shows him
what's waiting and carries the one button that authorizes it all.

  GET  /admin/refunds                  the dashboard page (notifier
                                       line + count/total header +
                                       APPROVE ALL + the full list,
                                       each row with a remove control)
  GET  /api/admin/refunds              the actionable list + digest
  GET  /api/admin/refunds/digest       the notifier digest as data —
                                       what patrol / consolidated
                                       report jobs read
  POST /api/admin/refunds/intake       queue a prepared refund
                                       (optionally from a ticket id)
  POST /api/admin/refunds/<id>/remove  strike an item before the click
  POST /api/admin/refunds/approve-all  THE CLICK: record the batch
                                       approval, execute under it

Execution ships INERT (refund_queue.execution_enabled()): with the
flag off, approve-all records the approval and parks the batch —
nothing touches Square. The live switch-on is a separate act.
"""
import html
import os
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("silvius.refunds")

refunds_bp = Blueprint("refunds", __name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path():
    # Resolved per call (same env order as db.py) so the path follows
    # the running config — and tests can point it at a scratch book.
    return (os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH')
            or os.path.join(BASE_DIR, 'silvius_data.db'))


def _conn():
    from db import get_connection
    return get_connection(_db_path())


def _admin_ok(req) -> bool:
    try:
        from app import _admin_key_valid  # type: ignore
        if _admin_key_valid(req):
            return True
    except Exception:
        pass
    # Standalone (lab/test) semantics — identical to
    # app._admin_key_valid (X-Admin-Key or Bearer vs ADMIN_API_KEY),
    # plus the owner's page door: the dashboard is a browser page,
    # which cannot set headers, so the key may ride as ?key= on the
    # PAGE route only. The API routes below are header-only.
    configured = (os.environ.get('ADMIN_API_KEY') or '').strip()
    if not configured:
        return False
    header_key = (req.headers.get('X-Admin-Key') or '').strip()
    auth_header = req.headers.get('Authorization') or ''
    bearer_key = (auth_header.split(' ', 1)[1].strip()
                  if auth_header.lower().startswith('bearer ') else '')
    return header_key == configured or bearer_key == configured


def _page_admin_ok(req) -> bool:
    if _admin_ok(req):
        return True
    configured = (os.environ.get('ADMIN_API_KEY') or '').strip()
    return bool(configured) and \
        (req.args.get('key') or '').strip() == configured


def _money(amount, currency='USD'):
    return f"{currency} {float(amount):,.2f}"


def _render_dashboard(digest_data, history, batches, key_qs):
    rows = []
    for item in digest_data['items']:
        age = (f"{item['age_hours']:g}h" if item.get('age_hours')
               is not None else '—')
        status = html.escape(item['status'])
        if item['status'] == 'failed' and item.get('error'):
            status += (' <span style="color:#b03a3a">('
                       + html.escape(item['error'][:80]) + ')</span>')
        rows.append(
            '<tr>'
            f"<td>{html.escape(item['ref_no'] or '')}</td>"
            f"<td>{html.escape(item['customer_no'] or '—')}<br>"
            f"<small>{html.escape(item['email'] or '')}</small></td>"
            f"<td>{html.escape(_money(item['amount'], item['currency']))}</td>"
            f"<td>{html.escape(item['reason'] or '')}</td>"
            f"<td>{html.escape(item['ticket_ref'] or '—')}</td>"
            f"<td>{html.escape(item['transaction_id'] or '—')}</td>"
            f"<td>{html.escape((item['requested_at'] or '')[:16].replace('T', ' '))}<br>"
            f"<small>{age} old</small></td>"
            f"<td>{status}</td>"
            f'<td><button onclick="removeItem({item["id"]})">Remove</button></td>'
            '</tr>')
    hist_rows = []
    for item in history:
        if item['status'] in ('pending', 'failed'):
            continue
        hist_rows.append(
            '<tr>'
            f"<td>{html.escape(item['ref_no'] or '')}</td>"
            f"<td>{html.escape(item['customer_no'] or '—')}</td>"
            f"<td>{html.escape(_money(item['amount'], item['currency']))}</td>"
            f"<td>{html.escape(item['status'])}</td>"
            f"<td>{html.escape(item['square_refund_id'] or item['removed_by'] or '')}</td>"
            '</tr>')
    batch_rows = []
    for b in batches:
        batch_rows.append(
            '<tr>'
            f"<td>{html.escape(b['batch_no'] or '')}</td>"
            f"<td>{html.escape(b['approved_by'])}</td>"
            f"<td>{html.escape((b['approved_at'] or '')[:16].replace('T', ' '))}</td>"
            f"<td>{b['item_count']} items · "
            f"{html.escape(_money(b['total_amount'], b['currency']))}</td>"
            f"<td>{html.escape(b['execution_mode'])}</td>"
            f"<td>{html.escape(b['status'])} "
            f"({b['executed_count']} done / {b['failed_count']} failed)</td>"
            '</tr>')
    key_js = html.escape(key_qs, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Owner's Refund Queue — Silvius</title>
<style>
 body {{ font-family: Georgia, serif; margin: 2rem auto; max-width: 1080px;
   padding: 0 1rem; color: #222; }}
 h1 {{ font-size: 1.5rem; }} h2 {{ font-size: 1.1rem; margin-top: 2rem; }}
 table {{ border-collapse: collapse; width: 100%; }}
 th, td {{ border-bottom: 1px solid #ddd; padding: .45rem .5rem;
   text-align: left; vertical-align: top; font-size: .92rem; }}
 .notifier {{ background: #fdf6e3; border: 1px solid #e6d48a;
   padding: .8rem 1rem; border-radius: 6px; font-size: 1.05rem; }}
 #approve-all {{ background: #1a7f37; color: #fff; border: 0;
   padding: .8rem 1.6rem; font-size: 1.05rem; border-radius: 6px;
   cursor: pointer; }}
 small {{ color: #666; }}
</style></head><body>
<h1>Owner's Refund Queue</h1>
<div class="notifier">🔔 {html.escape(digest_data['line'])}</div>
<p><strong>{digest_data['count']}</strong> refunds waiting ·
   <strong>{html.escape(_money(digest_data['total'], digest_data['currency']))}</strong>
   total</p>
<button id="approve-all" onclick="approveAll()">APPROVE ALL</button>
<p><small>One click authorizes the whole list. Items you remove first
 are not executed. Nothing here executes without this click.</small></p>
<table><thead><tr><th>Refund</th><th>Customer</th><th>Amount</th>
<th>Reason</th><th>Ticket</th><th>Transaction</th><th>Requested</th>
<th>Status</th><th></th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan="9">Nothing waiting.</td></tr>'}</tbody></table>
<h2>History</h2>
<table><thead><tr><th>Refund</th><th>Customer</th><th>Amount</th>
<th>Status</th><th>Square refund / removed by</th></tr></thead>
<tbody>{''.join(hist_rows) or '<tr><td colspan="5">No history yet.</td></tr>'}</tbody></table>
<h2>Approvals of record</h2>
<table><thead><tr><th>Batch</th><th>Approved by</th><th>When</th>
<th>Covered</th><th>Mode</th><th>Outcome</th></tr></thead>
<tbody>{''.join(batch_rows) or '<tr><td colspan="6">No approvals yet.</td></tr>'}</tbody></table>
<script>
const KEY = "{key_js}";
async function call(path, body) {{
  const r = await fetch(path, {{method: 'POST',
    headers: {{'Content-Type': 'application/json', 'X-Admin-Key': KEY}},
    body: JSON.stringify(body || {{}})}});
  if (!r.ok) {{ alert('Request failed: ' + r.status); return; }}
  location.reload();
}}
function approveAll() {{
  if (!confirm('Approve ALL refunds on this list?')) return;
  call('/api/admin/refunds/approve-all', {{approved_by: 'owner'}});
}}
function removeItem(id) {{
  if (!confirm('Strike this refund from the list? It will not be executed.')) return;
  call('/api/admin/refunds/' + id + '/remove', {{removed_by: 'owner'}});
}}
</script>
</body></html>"""


@refunds_bp.route("/admin/refunds", methods=["GET"])
def refunds_dashboard():
    if not _page_admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import refund_queue as rq
        conn = _conn()
        try:
            digest_data = rq.digest(conn)
            history = rq.list_all(conn)
            batches = rq.list_batches(conn)
        finally:
            conn.close()
        key_qs = (request.args.get('key') or
                  (request.headers.get('X-Admin-Key') or '')).strip()
        return _render_dashboard(digest_data, history, batches, key_qs), 200
    except Exception as e:
        logger.exception("refund dashboard failed: %s", e)
        return jsonify({"ok": False, "error": "dashboard unavailable"}), 500


@refunds_bp.route("/api/admin/refunds", methods=["GET"])
def api_admin_refunds():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import refund_queue as rq
        conn = _conn()
        try:
            digest_data = rq.digest(conn)
        finally:
            conn.close()
        return jsonify({"ok": True, **digest_data}), 200
    except Exception as e:
        logger.exception("refund queue read failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@refunds_bp.route("/api/admin/refunds/digest", methods=["GET"])
def api_admin_refunds_digest():
    """The notifier digest as data — patrol / consolidated report
    jobs read this line; it is also the dashboard's header."""
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import refund_queue as rq
        conn = _conn()
        try:
            d = rq.digest(conn)
        finally:
            conn.close()
        return jsonify({"ok": True, "count": d['count'],
                        "total": d['total'], "currency": d['currency'],
                        "oldest_age_hours": d['oldest_age_hours'],
                        "line": d['line']}), 200
    except Exception as e:
        logger.exception("refund digest failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@refunds_bp.route("/api/admin/refunds/intake", methods=["POST"])
def api_admin_refunds_intake():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        data = request.get_json(silent=True) or {}
        import refund_queue as rq
        conn = _conn()
        try:
            if data.get('ticket_id'):
                item = rq.enqueue_from_ticket(
                    conn, int(data['ticket_id']),
                    amount=data.get('amount'), reason=data.get('reason'),
                    transaction_id=data.get('transaction_id'))
            else:
                item = rq.enqueue_refund(
                    conn, email=data.get('email'),
                    amount=data.get('amount'), reason=data.get('reason'),
                    currency=data.get('currency') or 'USD',
                    ticket_id=data.get('ticket_id'),
                    ticket_ref=data.get('ticket_ref'),
                    transaction_id=data.get('transaction_id'),
                    ref_no=data.get('ref_no'))
        finally:
            conn.close()
        return jsonify({"ok": True, "item": item}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("refund intake failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@refunds_bp.route("/api/admin/refunds/<int:item_id>/remove", methods=["POST"])
def api_admin_refunds_remove(item_id):
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        data = request.get_json(silent=True) or {}
        import refund_queue as rq
        conn = _conn()
        try:
            item = rq.remove_item(
                conn, item_id,
                removed_by=data.get('removed_by') or 'owner',
                note=data.get('note'))
        finally:
            conn.close()
        return jsonify({"ok": True, "item": item}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("refund remove failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@refunds_bp.route("/api/admin/refunds/evidence/<email>", methods=["GET"])
def api_admin_refunds_evidence(email):
    """The D-playbook evidence pack for one subscriber (Fix Wave 2,
    money plan §3D): subscriber record, charges, recognition states,
    delivery proof, cancellations, ratings and refund history —
    assembled from standing records, ready for a dispute answer
    (Square gives the seller 7 days to submit evidence)."""
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import money_recognition as mk
        conn = _conn()
        try:
            pack = mk.evidence_pack(conn, email)
        finally:
            conn.close()
        return jsonify({"ok": True, "evidence": pack}), 200
    except Exception as e:
        logger.exception("evidence pack failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@refunds_bp.route("/api/admin/refunds/recognition", methods=["GET"])
def api_admin_refunds_recognition():
    """MK-1 held-vs-earned picture (Fix Wave 2): per-state counts and
    totals from the charge recognition ledger. A graduation pass
    runs first so the numbers are current."""
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import money_recognition as mk
        conn = _conn()
        try:
            graduated = mk.refresh_graduation(conn)
            data = mk.summary(conn)
        finally:
            conn.close()
        return jsonify({"ok": True, "recognition": data,
                        "graduated_this_pass": graduated}), 200
    except Exception as e:
        logger.exception("recognition summary failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@refunds_bp.route("/api/admin/refunds/approve-all", methods=["POST"])
def api_admin_refunds_approve_all():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        data = request.get_json(silent=True) or {}
        import refund_queue as rq
        conn = _conn()
        try:
            batch = rq.approve_all(
                conn, approved_by=data.get('approved_by') or 'owner')
        finally:
            conn.close()
        return jsonify({"ok": True, "batch": batch}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("approve-all failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500
