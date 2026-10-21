"""Silvius Blueprints — package init.
Import blueprints here so app.py is just glue.

Usage in app.py:
    from blueprints.support import support_bp
    app.register_blueprint(support_bp)

Each blueprint is self-contained with its own routes, DB helpers, and templates.
The monolith app.py (7,109 lines) will shrink as more routes migrate here.
"""
