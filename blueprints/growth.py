"""
Blueprint: growth — lead acquisition, SEO agents, scheduler-board.

Routes:
  /api/admin/growth/schedule, /api/admin/growth/lead/update
  /api/agent-factory/*, /api/agents/*

This enforces the "8 AI Agents" separation for sales/testing phase.
"""
from flask import Blueprint
growth_bp = Blueprint("growth", __name__)
