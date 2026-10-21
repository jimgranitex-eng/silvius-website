"""
Blueprint: content — reservoir, delivery, newsletter generation, vault.

Routes to migrate:
  /api/admin/reservoir/status, /api/admin/force-fill-reservoir
  /api/admin/delivery-status, /api/admin/delivery-batches
  /admin/studio/*, /api/admin/studio/*
  /api/unlock-edition

app.register_blueprint(content_bp)
"""
from flask import Blueprint
content_bp = Blueprint("content", __name__)
