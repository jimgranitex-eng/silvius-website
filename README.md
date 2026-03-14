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

A minimal Flask engine lives in `app.py`. It handles:

- linking to Square checkout pages (three-tier URLs in `index.html`)
- processing payment webhooks (`/square-webhook`)
- generating newsletters via OpenAI (`/generate-daily-newsletter`)
- feeding dashboard stats (`/api/dashboard-stats`)

### Running locally

```bash
python -m venv venv
venv\\Scripts\\activate    # Windows
# or `source venv/bin/activate` on macOS/Linux
pip install -r requirements.txt
python app.py
```

The server listens on port `5000` by default. Required environment variables for local testing/deploy:

- `SQUARE_ACCESS_TOKEN` — Square API token
- `SQUARE_WEBHOOK_SECRET` — required: webhooks are verified and the server will reject unsigned requests
- `RESEND_API_KEY` — optional, for email delivery
- `RESEND_FROM_EMAIL` — optional but recommended: verified sender address/domain in Resend (example: `newsletter@silvius.world`)
- `RESEND_FORCE_ONBOARDING_FROM` — optional temporary test switch (`true`/`1`) to force `onboarding@resend.dev`
- `OPENAI_API_KEY` / `GROK_API_KEY` — optional, for AI generation
- `GEMINI_API_KEY` — required for Div 4 writer/auditor generation
- `YOUTUBE_API_KEY` — optional but recommended for A-403 visual asset forging
- `ADMIN_API_KEY` — required for admin endpoints (system fails-closed without this)

Recommended local Python runtime: `3.11.x` (some dependencies are unstable on bleeding-edge pre-release Python versions).

Key backend endpoints:

- `POST /start-trial` — start a 3-day trial (JSON: `{ "email": "you@example.com" }`)
- `POST /square-webhook` — payment webhook (HMAC-SHA256 verified via `SQUARE_WEBHOOK_SECRET`)
- `GET /api/stats` — returns subscriber count and revenue estimate
- `GET /api/storefront-preview?topic=...` — returns a storefront preview JSON
- `GET|POST /api/office/theme` — read or set the Editorial Mandate (admin only for POST)

## Deployment

- Front end (`index.html`/`admin.html`) can be hosted on GitHub Pages or any static host.
- Backend (`app.py`) must run on a platform that supports Python (Render, PythonAnywhere, Heroku, etc.).

When deploying, update `BACKEND_BASE_URL` in the HTML or use environment injection so the front end knows where to send API requests.

## Dashboard

The admin dashboard is `admin.html`. Keep it private or behind basic auth. It connects to the backend for real‑time agent and revenue stats.


---
*Keep this repository lean – secrets go in environment variables, and the SQLite database is ignored.*
