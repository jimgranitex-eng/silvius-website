# 🏗️ PROJECT — Operational Log
> **System:** Silvius Newsletter Empire OS  
> **Last Updated:** 2026-07-01 23:22 EST  
> **Current Version:** v10.0.0-A++ | 2026-07-01 | A++_DEEP_AUDIT_OVERHAUL  
> **Status:** 🟢 OPERATIONAL  
> **Git:** `origin: https://github.com/jimgranitex-eng/silvius-website.git`  
> **Latest Commit:** `831639c30b6bd61cf9eaf886a917959f0cafb3d6`

---

## 📋 Project Overview

**Silvius** (a.k.a. "Newsletter Empire OS") is a **subscription-based, AI-curated newsletter platform**. It markets itself as a "fully autonomous newsletter business with AI Marketing Department and AI Customer Service Center."

### Core Functionality:
- Trial signup with 3-day free trial
- AI content generation/sanitization (Gemini + Claude)
- "Content reservoir" of pre-cached newsletters
- VIP portal unlock via HMAC-SHA256 signed tokens
- Email delivery via Resend API
- Admin dashboard to command an "AI army" of agents
- Stripe payment integration for premium plans
- A/B testing framework for sales pages

---

## 🏛️ Tech Stack

| Layer | Technology | Notes |
|-------|-----------|-------|
| **Backend** | Python Flask | `app.py` (~3,432 lines, primary entrypoint) |
| **Database** | SQLite | `silvius_data.db` (11 tables) |
| **AI/LLM** | Google Gemini, Claude (proxy), OpenAI SDK | Multi-provider with fallback |
| **Email** | Resend SDK | Portal-link email model |
| **Scraping** | feedparser, newspaper3k, beautifulsoup4, bleach, lxml | RSS + article extraction |
| **Background** | Celery + Redis (optional) | `celery_app.py` |
| **Scheduling** | APScheduler | Periodic tasks |
| **Payments** | Stripe | Subscription management |
| **Frontend** | Static HTML/JS | `index.html`, `admin.html`, `templates/` |
| **Server** | Gunicorn (Prod) / Waitress (Alt) | `Procfile` |
| **Python** | 3.11.11 | `runtime.txt` |
| **Deployment** | Render.com | `.render-deploy-plan.md` |

---

## 📁 Project Structure

```
silvius-website/
├── app.py                    # Main Flask application (3,432 lines)
├── v2_engine.py              # V2 deep synthesis engine
├── engine.py                 # Legacy engine
├── celery_app.py             # Celery background worker config
├── dashboard_routes.py       # Admin dashboard route handlers
├── dashboard_helpers.py      # Dashboard utility functions
├── openai_client.py          # OpenAI SDK wrapper
├── agents/                   # Modular agent package
│   ├── content_engine.py     # Fallback content generator (42 lines)
│   ├── delivery_agent.py     # Email delivery wrapper (32 lines)
│   └── compliance_desk.py    # Content compliance evaluator
├── templates/                # Jinja2 HTML templates
├── assets/                   # Static CSS/JS/images
├── scripts/                  # Utility/maintenance scripts (30+)
├── docs/                     # Documentation
├── tests/                    # Test suite
├── archive/                  # Legacy code, patches, simulators
├── hotfixes/                 # Emergency patches
├── patches/                  # Applied patches
├── vault/                    # Secure storage
├── tools/                    # Development tools
├── cleanup/                  # Cleanup scripts
├── sales-v*.html             # A/B test sales pages (6 variants)
├── sample-v*.html            # A/B test sample pages (5 variants)
├── sector_studio_v6_*.py     # Sector Studio iterations (v6.1-v6.4)
└── *.md                      # Audit reports, deployment guides
```

---

## 🗄️ Database Schema (11 Tables)

| Table | Purpose |
|-------|---------|
| `app_settings` | Key-value configuration store |
| `subscribers` | User accounts, plans, trial expiry, A/B version |
| `delivery_logs` | Email send audit trail |
| `content_reservoir` | Pre-generated newsletter HTML cache |
| `legal_reviews` | Content compliance audit records |
| `agent_audit` | AI agent task logging (tokens, cost) |
| `agent_shifts` | Agent work shift tracking |
| `system_logs` | Application log messages |
| `revenue_ledger` | Payment transaction records |

---

## 🔐 Security Architecture

| Feature | Implementation |
|---------|---------------|
| **HMAC Tokens** | SHA-256 signed unlock tokens (24h expiry) |
| **Rate Limiting** | In-memory token bucket (10 req/min default) |
| **Kill Switch** | `system_killed` app_setting blocks all operations |
| **Division Gates** | Per-division active/inactive toggles |
| **Admin Auth** | Header-based API key (`X-Admin-Key` or Bearer) |
| **HTML Sanitization** | BS4 + bleach whitelist (no script/iframe) |
| **CORS** | Flask-CORS with wildcard origins |
| **Fail-Closed Delivery** | No API key = no send (unless sim explicitly enabled) |

---

## 🌐 Key Routes

| Route | Method | Purpose |
|-------|--------|---------|
| `/` | GET | Landing page (`index.html`) |
| `/start-trial` | POST | Trial signup → reservoir seed → email send |
| `/api/unlock-edition` | GET | Token-verified newsletter portal access |
| `/ping` | GET | Health check |
| `/legal` | GET | Legal overview page |
| `/privacy` | GET | Privacy policy |
| `/terms` | GET | Terms of service |
| `/admin/*` | Various | Admin dashboard routes |

---

## 📅 Timeline & Version History

| Date | Version | Milestone |
|------|---------|-----------|
| 2026-07-01 | v10.0.0-A++ | **Deep audit overhaul** — HMAC tokens, kill switch, A++ prompts |
| 2026-06-22 | v9.2.9 | Backup created, narrative fix applied |
| 2026-06-11 | v9.2.x | FBI Forensic Autopsy Report generated |
| 2026-05-20 | v9.2.x | Assistant update patch applied |
| 2026-05-06 | v9.2.0 | FBI Forensic Audit sync, compliance scoring |
| 2026-05-05 | v7.x-v9.x | Rapid iteration: content engine, delivery agent modularization |
| 2026-05-05 | v6.4 | Structured curation router, sector studio |
| 2026-05-05 | v6.1-v6.3 | Sector Studio iterations |
| 2026-05-03 | — | Full autopsy report generated |
| 2026-04-26 | v6.x | Repair and upgrade plan initiated |
| 2026-04-11 | — | Fair use recipe API catchall hotfix |

---

## 🔑 Configuration (Environment Variables)

| Variable | Default | Purpose |
|----------|---------|---------|
| `FLASK_SECRET_KEY` | `dev-silvius-secret` | Flask session signing |
| `TOKEN_SECRET` | Flask secret key | HMAC token signing |
| `ADMIN_API_KEY` | — | Admin dashboard authentication |
| `RESEND_API_KEY` | — | Email delivery API |
| `GEMINI_API_KEY` | — | Google Gemini AI |
| `AI_PROXY_URL` | — | Claude proxy endpoint |
| `STRIPE_SECRET_KEY` | — | Stripe payments |
| `SILVIUS_DB_PATH` | `./silvius_data.db` | SQLite database path |
| `DEBUG` | `false` | Debug logging toggle |
| `RATE_LIMIT_PER_MIN` | `10` | Trial signup rate limit |
| `ALLOW_SIMULATE_DELIVERY` | `0` | Email simulation mode |

---

## 📊 Version Constants (app.py:226-229)

```python
CURRENT_ENGINE_VERSION = "v10.0.0-A++ | 2026-07-01 | A++_DEEP_AUDIT_OVERHAUL"
CURRENT_NEWSLETTER_VERSION = "v10.0.0-A++ | 2026-07-01 | A++_DEEP_AUDIT_OVERHAUL"
FORENSIC_AUDIT_STAMP = "A++-DEEP-AUDIT-v10.0.0 | 2026-07-01 | ALL_SYNCED_A++"
FORENSIC_AUDIT_DATE = "2026-07-01T17:11:00Z"
```

---

## 📝 Code Snippet — App Bootstrap

```python
# app.py:1-50 (condensed)
import os, sqlite3, hashlib, hmac, threading, time, requests
import feedparser
from flask import Flask, request, jsonify, render_template, session
from flask_cors import CORS

# Agent imports (fail-safe)
try:
    import agents.content_engine as content_engine
    import agents.delivery_agent as delivery_agent
    import agents.compliance_desk as compliance_desk
except Exception:
    content_engine = delivery_agent = compliance_desk = None

# Feature flags
HAS_RESEND = HAS_CELERY = HAS_REDIS = HAS_STRIPE = False
HAS_FEEDPARSER = HAS_NEWSPAPER = HAS_BS4 = HAS_GENAI = False

# Flask app
app = Flask(__name__, template_folder='templates', static_folder='assets')
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'dev-silvius-secret')
```

---

## 📝 Code Snippet — Database Helpers

```python
# app.py:305-382 (condensed)
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def execute_sql(query, params=(), commit=False, fetch_lastrowid=False):
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(query, params)
        if statement.startswith(('SELECT', 'WITH', 'PRAGMA')):
            return cur.fetchall()
        if commit: conn.commit()
        if fetch_lastrowid: return cur.lastrowid
        return cur.rowcount
    finally:
        cur.close(); conn.close()

def fetch_one(query, params=()):
    # Returns dict or None
    ...

def scalar(query, params=()):
    # Returns first column value or None
    ...
```

---

## 📈 Grade: B

| Criteria | Score | Notes |
|----------|-------|-------|
| Functionality | ✅ A | Full newsletter platform with AI, delivery, payments |
| Security | ✅ A- | HMAC tokens, kill switch, rate limiting, sanitization |
| Architecture | ⚠️ C+ | 3,432-line monolithic app.py; agents/ helps but limited |
| Code Quality | ⚠️ B- | Extensive inline comments but high complexity |
| Documentation | ✅ A- | Multiple audit reports, deployment guides, READMEs |
| Testing | ⚠️ C | Some test files exist but coverage appears limited |
| DevOps | ✅ B+ | Render deployment, Procfile, runtime.txt, backup scripts |
| Maintainability | ⚠️ C+ | Many backup files, audit reports suggest "filesystem cancer" |
| AI Integration | ✅ A | Multi-provider (Gemini + Claude) with graceful fallback |
| Audit Trail | ✅ A | Comprehensive logging across all systems |

**Overall: B** — Feature-rich newsletter platform with strong security and AI integration. Primary concerns are the monolithic architecture (3,432-line app.py), accumulated technical debt (many backup/audit files), and limited test coverage. The agents/ package is a good start toward modularization but more decomposition is needed.

---

## 🚨 Known Issues (from Audit Reports)

1. **Monolithic app.py** — 3,432 lines, high complexity, hard to maintain
2. **Filesystem Cancer** — Accumulated .bak, .pyc, audit files (cleanup_repository() exists to address this)
3. **Limited Test Coverage** — No dedicated unit tests for delivery/curation
4. **SQLite Limitations** — Single-writer bottleneck for production scale
5. **Duplicate Content** — Fuzzy dedup helps but "Duplicate Graveyard" was a known issue
6. **AI Fallback Quality** — Local formatter output is functional but not premium quality

---

## 🔄 Update Log

| Timestamp | Change |
|-----------|--------|
| 2026-07-01 23:22 | Initial log created — full project audit |

---

*This file is a living document. Update whenever project-level changes are made.*