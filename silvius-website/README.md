# Newsletter Empire OS

**Fully autonomous newsletter business with AI Marketing Department and AI Customer Service Center.**

## 🚀 Quick Start (30 Seconds)

1. **Download** all files to your computer or clone the repository.
2. **Run the backend** (optional for local testing) or deploy to Render/PythonAnywhere.
3. **Open** `index.html` in any modern browser and start collecting subscribers.
4. **Command** your AI army via the admin dashboard (`admin.html`).

## 🤖 AI Departments

### Marketing AI (Autonomous Customer Acquisition)
- **8 AI Agents** working 24/7 across multiple channels:
  - Reddit Scout (value-add marketing)
  - Forum Hunter (authority building)
  - SEO Optimizer (long-tail ranking)
  - Email Outreach (automated sequences)
  - Partnership Bot (newsletter swaps)
  - Twitter/LinkedIn automation
  - Quora Answer Bot
  - YouTube Commenter

**Features:**
- Real-time lead acquisition stream
- Automatic A/B testing
- 30-language campaign support
- Zero ad spend (organic only)
- Conversion tracking per channel

### Customer Service AI (Fully Autonomous)
- **Tier 1 (Instant):** Password resets, billing, FAQs
- **Tier 2 (Hybrid):** Technical support, retention
- **Tier 3 (Human):** Escalated complaints only

**Capabilities:**
- Multi-language support (30 languages)
- Real-time chat handling
- Sentiment analysis
- Automatic refunds (policy-based)
- Satisfaction scoring
- Human escalation protocols

## 📁 File Structure

```
/newsletter-empire-os/
  │ index.html          # public signup/payment page
  │ admin.html          # hidden AI dashboard
  │ app.py              # Flask backend (checkout, webhook, stats)
  │ README.md           # this document
  │ .gitignore          # ignore Python and node artifacts
  │ config/settings.json
  └─ assets/
       css/dashboard.css
       js/*.js         # client-side modules
```

## Installation

1. **Clone** the repo and open it in your editor.
2. The `index.html` file is the storefront where visitors subscribe; it talks to a backend server running `app.py`.

## Backend (Python/Flask)

The active Flask engine lives in `app.py`. It handles:

- trial signup and issue delivery (`/start-trial`)
- VIP unlock flow and archive rendering (`/api/unlock-edition`)
- admin metrics and tank controls (`/api/admin/*`)
- RSS aggregation, Flash Briefing fallback, and sanitized newsletter storage
- delivery logging to `delivery_logs`

### Running locally

```bash
python -m venv venv
venv\\Scripts\\activate    # Windows
# or `source venv/bin/activate` on macOS/Linux
pip install -r requirements.txt
python app.py
```

The server listens on port `5000` by default. Copy `.env.example` to `.env` and set the values needed for your environment.

Key environment variables for local testing/deploy:

- `ADMIN_API_KEY` — required for admin endpoints (system fails-closed without this)
- `DB_PATH` — optional SQLite path override (defaults to `silvius_data.db`)
-- `RESEND_API_KEY` — required for live delivery. If omitted, delivery will be blocked by default.
  To explicitly allow simulated sends for local testing set `ALLOW_SIMULATE_DELIVERY=1` (not recommended in production).
- `GEMINI_KEY` — optional model key for future content extensions
- `SKIP_INIT_SEED` — set to `1` for CI/smoke tests to skip network-backed boot seeding
- `REDIS_URL` — optional unless running Celery workers

Recommended local Python runtime: `3.11.x` (some dependencies are unstable on bleeding-edge pre-release Python versions).

Key backend endpoints:

- `POST /start-trial` — create/update a subscriber, reserve an issue, and send the unlock email
- `GET /api/unlock-edition?token=...` — render the legal gateway / VIP dashboard
- `GET /api/stats` — returns subscriber count and revenue estimate
- `GET /api/health` — health probe
- `GET /api/admin/seed-status` — reservoir status (admin)
- `POST /api/admin/run-cloud-scout` — refill reservoir for a topic (admin)
- `POST /api/admin/purge-tank` — delete tank contents (admin)
- `GET /api/admin/system-status` — admin dashboard KPI snapshot
- `GET|POST /api/office/theme` — read or set the Editorial Mandate (admin only for POST)

## Deployment

- Front end (`index.html`/`admin.html`) can be hosted on GitHub Pages or any static host.
- Backend (`app.py`) must run on a platform that supports Python (Render, PythonAnywhere, Heroku, etc.).

When deploying, update `BACKEND_BASE_URL` in the HTML or use environment injection so the front end knows where to send API requests.

## Dashboard

The admin dashboard is `admin.html`. Keep it private or behind an auth layer. It connects to the backend for real-time tank, delivery, and KPI stats. Legacy admin helper routes are still supported for compatibility with older dashboard actions.

## Safety and architecture notes

- Newsletter HTML is sanitized before being stored in `finished_newsletter`; the raw generated HTML is preserved in `raw_newsletter` for audit/debugging.
- When scrapers are blocked by paywalls, the app switches to a premium Flash Briefing layout instead of rendering a broken one-line article.
- Delivery attempts are recorded in `delivery_logs` for simulated, sent, failed, and error outcomes.
- For heavier workloads, a Celery worker scaffold lives in `celery_app.py` and can seed content or deliver queued issues using Redis.


---
*Keep this repository lean – secrets go in environment variables, and the SQLite database is ignored.*
