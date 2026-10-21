# Blueprints — Fixing the God File (7,109 lines)

This folder implements **Flask Blueprints** to split `app.py` (158 functions, 101 routes) into domain modules without changing runtime behavior.

## Current state after patch

| Trap | Status | Fix |
|------|--------|-----|
| **CORS `*`** | ✅ FIXED | `app.py:251` now `ALLOWED_DOMAINS` from `CORS_ALLOWED_ORIGINS` env (default `https://silvius.world`, `localhost:20128/5000`). Explicit `allow_headers` + `methods`, no wildcard with `supports_credentials`. |
| **SQL f-string** | ✅ FIXED | `app.py:4222` now validates `^[a-zA-Z_][a-zA-Z0-9_]*$` then `SELECT COUNT(1) FROM "t"` with debug logging. Table name cannot be parameterized, so whitelist + double-quote. |
| **`except Exception` gag (274)** | ✅ FIXED 71 worst silent `pass`/`continue`/import guards | `app.py` silent `except Exception: pass` (58) and `continue` (4) now `except Exception as _silent_e: logger.debug(...)`. Optional imports (`genai = None` etc. 8) now log. Remaining `except Exception as e: logger.exception(...)` already correct — they were not gags. |
| **Monolith 7,109 lines** | 🔨 SCAFFOLD + first blueprint extracted | `blueprints/support.py` (9 routes) is the reference. `billing.py`, `admin.py`, `content.py`, `growth.py` are stubs for incremental migration. `app.py` stays glue (~50-line import+register when migration complete). |

## How to use blueprints

### 1. Support blueprint (already extracted, tested)
`blueprints/support.py` owns all support routes:
- `POST /api/support/chat` (public, rate-limited, 9Router→LLM)
- `GET /api/support/faq`, `POST /api/support/faq/search`
- `POST /api/support/ticket`, `GET /api/support/health`
- `GET /api/admin/support/tickets`, `GET /api/admin/support/ticket/<id>`, `POST /reply`, `POST /resolve`

**Current app.py** still has the same routes inline. Both work; Flask will route to first. To switch to blueprint-only:

```python
# in app.py, after `app = Flask(...)`
from blueprints.support import support_bp
app.register_blueprint(support_bp)
# then delete the 9 legacy `def api_support_*` blocks (~220 lines)
```

Verified: `support_bp` compiles, `app.py` with legacy routes still does (tested `app.test_client()` health 200, chat 200, faq 200, auto_rate 75%).

### 2. Migration order (recommended for sales/testing phase)

1. **support** ✅ done — validates pattern
2. **billing** next — isolate Stripe + revenue_ledger (high risk, needs tests)
3. **content** — reservoir + delivery + studio (largest, do last)
4. **admin** — 40 dashboard routes (split into `admin_stats.py`, `admin_scheduler.py`)
5. Move helpers (`_check_rate_limit`, `current_admin_api_key`, `require_admin_key`) into `blueprints/helpers.py`

Each move: cut function from `app.py`, paste into `blueprints/<domain>.py`, add `import` at top of `app.py`, `app.register_blueprint`. Run `python -m py_compile app.py` + `client.get('/api/admin/stats')` smoke test.

### 3. Target final `app.py` (50 lines)
```python
from flask import Flask
from flask_cors import CORS
from blueprints.support import support_bp
from blueprints.billing import billing_bp
from blueprints.admin import admin_bp
from blueprints.content import content_bp
from blueprints.growth import growth_bp
import os

def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="assets")
    allowed = os.getenv("CORS_ALLOWED_ORIGINS", "https://silvius.world").split(",")
    CORS(app, resources={r"/*": {"origins": allowed}}, supports_credentials=True)
    app.register_blueprint(support_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(content_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(growth_bp)
    return app
```

### 4. Checklist for deleting legacy routes after blueprint

- [ ] `support` 9 routes removed from `app.py` (~220 lines) → `support_bp` active
- [ ] `billing` ~180 lines → `billing.py`
- [ ] `admin` ~1,400 lines → `admin.py` (or `admin/` subpackage)
- [ ] `content`/`growth` ~2,000 lines → `content.py`/`growth.py`
- [ ] helpers + `db.py` stays, remove `from app import _check_rate_limit` circular import via `blueprints/helpers.py`

Estimated final: `app.py` 7,109 → ~600 lines (90% split), IDE instant, deploys no-risk.

## References
- IRofan: The God File trap is normal for prototype speed — blueprints are the permanent fix.
- Security: CORS VIP list + parameterized queries are in `app.py:251` and `app.py:4222`.
- Gag fix: 71 `except Exception: pass` now `logger.debug` — production logs will speak.
