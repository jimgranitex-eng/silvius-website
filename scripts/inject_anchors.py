#!/usr/bin/env python3
"""
Idempotent anchor injector for app.py
- Inserts [SYSTEM_ID: ... _START] and [SYSTEM_ID: ... _END] comment blocks around major sections.
- Will skip anchors that already exist.
- Creates a backup app.py.bak before writing.
"""
import io
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_PATH = REPO_ROOT / 'app.py'
BACKUP_PATH = REPO_ROOT / 'app.py.bak'

anchors = [
    {
        'name': 'IMPORTS_AND_BOOTSTRAP',
        'start_match': 'import os',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: IMPORTS_AND_BOOTSTRAP_START]\n# RESPONSIBILITY: Module imports and Flask bootstrap (logging, app creation, CORS)\n# ==========================================",
        'end_match': 'def generate_article_batch(',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: IMPORTS_AND_BOOTSTRAP_END]\n# ==========================================",
    },
    {
        'name': 'CONTENT_CURATOR_AGENT',
        'start_match': 'def generate_article_batch(',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: CONTENT_CURATOR_AGENT_START]\n# RESPONSIBILITY: Scrape, Sieve, and Format Briefings\n# ==========================================",
        'end_match': 'return articles',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: CONTENT_CURATOR_AGENT_END]\n# ==========================================",
    },
    {
        'name': 'DB_HELPERS',
        'start_match': "DB_PATH = os.environ.get('SILVIUS_DB_PATH')",
        'start_marker': "# ==========================================\n# [SYSTEM_ID: DB_HELPERS_START]\n# RESPONSIBILITY: Database configuration and helper functions\n# ==========================================",
        'end_match': 'DB_PATH = _DB_PATH',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: DB_HELPERS_END]\n# ==========================================",
    },
    {
        'name': 'CONFIG',
        'start_match': 'DB_PATH = _DB_PATH',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: CONFIG_START]\n# RESPONSIBILITY: Global runtime constants and status\n# ==========================================",
        'end_match': 'def current_admin_api_key(',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: CONFIG_END]\n# ==========================================",
    },
    {
        'name': 'UTILITIES',
        'start_match': 'def _utc_now_iso(',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: UTILITIES_START]\n# RESPONSIBILITY: Utility helper functions\n# ==========================================",
        'end_match': 'def seed_reservoir_if_empty(',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: UTILITIES_END]\n# ==========================================",
    },
    {
        'name': 'SEED_RESERVOIR',
        'start_match': 'def seed_reservoir_if_empty(',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: SEED_RESERVOIR_START]\n# RESPONSIBILITY: Populate content reservoir when empty (seed/fill operations)\n# ==========================================",
        'end_match': '# ========================== DELIVERY AGENT',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: SEED_RESERVOIR_END]\n# ==========================================",
    },
    {
        'name': 'DELIVERY_AGENT',
        'start_match': '# ========================== DELIVERY AGENT',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: DELIVERY_AGENT_START]\n# RESPONSIBILITY: Delivery agent - email dispatch and provider integration\n# ==========================================",
        'end_match': '# --- Simple static routes: root and admin aliases ---',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: DELIVERY_AGENT_END]\n# ==========================================",
    },
    {
        'name': 'STATIC_ROUTES',
        'start_match': '# --- Simple static routes: root and admin aliases ---',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: STATIC_ROUTES_START]\n# RESPONSIBILITY: Simple routes (index, admin aliases)\n# ==========================================",
        'end_match': 'def _utc_now_iso(',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: STATIC_ROUTES_END]\n# ==========================================",
    },
    {
        'name': 'ADMIN_API_ROUTES',
        'start_match': 'def rate_issue(',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: ADMIN_API_ROUTES_START]\n# RESPONSIBILITY: Admin and API endpoints for legal, reservoir, telemetry, and control\n# ==========================================",
        'end_match': 'def api_catchall(',
        'end_marker': "# ==========================================\n# [SYSTEM_ID: ADMIN_API_ROUTES_END]\n# ==========================================",
    },
    {
        'name': 'CATCHALL_AND_MAIN',
        'start_match': 'def api_catchall(',
        'start_marker': "# ==========================================\n# [SYSTEM_ID: CATCHALL_AND_MAIN_START]\n# RESPONSIBILITY: Catch-all API and application run guard\n# ==========================================",
        'end_match': "if __name__ == '__main__':",
        'end_marker': "# ==========================================\n# [SYSTEM_ID: CATCHALL_AND_MAIN_END]\n# ==========================================",
    },
]

# Read original
if not APP_PATH.exists():
    print('app.py not found at', APP_PATH)
    sys.exit(2)

orig = APP_PATH.read_text(encoding='utf-8')
if 'SYSTEM_ID' in orig:
    print('Anchor markers already detected in file; aborting to avoid double-insert. No changes made.')
    sys.exit(0)

# Backup
APP_PATH.with_suffix('.py.bak').write_text(orig, encoding='utf-8')

lines = orig.splitlines()
new_lines = []

# Track which anchors have been started/ended
started = {a['name']: False for a in anchors}
ended = {a['name']: False for a in anchors}

# Helper: check start matches in order and insert marker before line when matched
for idx, raw in enumerate(lines):
    line = raw
    stripped = line.strip()

    # Check for any start markers to insert BEFORE this line
    for a in anchors:
        if not started[a['name']] and not ended[a['name']]:
            # simple containment/startswith check
            if stripped.startswith(a['start_match']):
                # insert start marker
                new_lines.append(a['start_marker'])
                started[a['name']] = True
    # Append current line
    new_lines.append(line)

    # Check for end markers to insert AFTER this line (only for anchors that have started)
    for a in anchors:
        if started[a['name']] and not ended[a['name']]:
            # If end_match is a comment header (starts with #) we compare startswith; else exact/startswith
            if a['end_match'].startswith('#'):
                if stripped.startswith(a['end_match'].lstrip()):
                    new_lines.append(a['end_marker'])
                    ended[a['name']] = True
            else:
                if stripped.startswith(a['end_match']):
                    # For some end markers we want to place end AFTER the matched line; we'll append marker now.
                    new_lines.append(a['end_marker'])
                    ended[a['name']] = True

# Safety: ensure any anchors that started but didn't end get closed at EOF
for a in anchors:
    if started[a['name']] and not ended[a['name']]:
        new_lines.append('\n' + a['end_marker'])
        ended[a['name']] = True

out = '\n'.join(new_lines) + '\n'
APP_PATH.write_text(out, encoding='utf-8')
print('Anchors injected (idempotent). Backup written to', BACKUP_PATH)
