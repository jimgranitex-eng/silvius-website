import os
from flask import send_from_directory, redirect
from app import app


@app.route('/')
def serve_index():
    """Serve the main landing page at the root URL."""
    base_dir = os.path.abspath(os.path.dirname(__file__))
    nested_dir = os.path.join(base_dir, 'silvius-website')

    # Prefer the nested folder (created by nested clone) if it contains the file
    if os.path.exists(os.path.join(nested_dir, 'index.html')):
        return send_from_directory(nested_dir, 'index.html')
    return send_from_directory(base_dir, 'index.html')


# Public admin UI route: support legacy /admin and /command-center paths
@app.route('/admin')
@app.route('/command-center')
def serve_admin():
    base_dir = os.path.abspath(os.path.dirname(__file__))
    nested_dir = os.path.join(base_dir, 'silvius-website')

    # Prefer nested clone copy if present
    if os.path.exists(os.path.join(nested_dir, 'admin.html')):
        return send_from_directory(nested_dir, 'admin.html')

    # Serve template-based admin UI if present under templates/
    templates_path = os.path.join(base_dir, 'templates')
    if os.path.exists(os.path.join(templates_path, 'admin.html')):
        return send_from_directory(templates_path, 'admin.html')

    # Fall back to root admin.html if present
    if os.path.exists(os.path.join(base_dir, 'admin.html')):
        return send_from_directory(base_dir, 'admin.html')

    return "Not Found", 404


@app.route('/admin.html')
@app.route('/admin.hmtl')
def admin_redirect():
    # Keep legacy links working by redirecting to canonical /admin
    return redirect('/admin')


@app.route('/<path:filename>.html')
def serve_static_html(filename):
    """Serve admin.html, vip_portal.html, and other static .html files.

    This route only matches explicit `*.html` URLs so API endpoints like
    `/start-trial` are not accidentally claimed by a static catch-all.
    """
    base_dir = os.path.abspath(os.path.dirname(__file__))
    nested_dir = os.path.join(base_dir, 'silvius-website')

    filename = f"{filename}.html"

    # Check nested folder first (where nested clone places files)
    if os.path.exists(os.path.join(nested_dir, filename)):
        return send_from_directory(nested_dir, filename)

    # Fallback to repository root
    if os.path.exists(os.path.join(base_dir, filename)):
        return send_from_directory(base_dir, filename)

    return "Not Found", 404
