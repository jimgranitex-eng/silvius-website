"""
Blueprint: admin — dashboard stats, system_status, scheduler-board, live-feed.

Extract 40+ admin routes:
  /api/admin/stats, /api/admin/system-status, /api/admin/live-feed
  /api/admin/scheduler-board/*, /api/admin/scheduler/*

Migrate one group at a time.

app.register_blueprint(admin_bp, url_prefix="/api/admin")
"""
from flask import Blueprint
admin_bp = Blueprint("admin", __name__)

# TODO: incremental migration — see support.py for pattern.
