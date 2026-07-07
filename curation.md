# 🧠 CURATION SYSTEM — Operational Log
> **System:** Silvius Newsletter Empire OS — Content Engine / Intelligence Pipeline  
> **Last Updated:** 2026-07-01 23:21 EST  
> **Current Version:** v10.0.0-A++ | 2026-07-01 | A++_DEEP_AUDIT_OVERHAUL  
> **Status:** 🟢 OPERATIONAL (AI-Optional, Multi-Pipeline)

---

## 📋 System Overview

The curation system is the **content-generation pipeline** that aggregates RSS/news feeds, scrapes article content, synthesizes "intelligence briefings," and stores them in the `content_reservoir` SQLite table as sanitized HTML ready for delivery.

### Architecture:
```
RSS Feed (Google News) → Article Scraping (newspaper3k/BS4) → 
Master Dossier Assembly → AI Synthesis (Gemini/Claude) OR Local Formatter →
Premium Newsletter HTML → Content Reservoir → Delivery System
```

### Dual Pipeline Model:
- **AI ON** → V2 Deep Synthesis (Gemini/Claude generates magazine-style narrative)
- **AI OFF** → V1 Autonomous Scraper (local formatter builds editorial HTML from raw text)

---

## 🔧 Key Components

| Component | File | Purpose |
|-----------|------|---------|
| `generate_article_batch()` | `app.py:1118-1499` | V1 pipeline: RSS → scrape → format → store |
| `generate_article_batch_v2()` | `app.py:1502-1557` | V2 pipeline: RSS → scrape → AI deep synthesis |
| `smart_pipeline_router()` | `app.py:1560-1585` | Traffic cop: routes AI ON→V2, AI OFF→V1 |
| `smart_pipeline_router_v6_4()` | `app.py:1649-1671` | v6.4 router with structured curation mode |
| `seed_reservoir_if_empty()` | `app.py:1674-1709` | Purge stale → generate → persist to DB |
| `run_ai_task()` | `app.py:917-1043` | Cognitive engine (Gemini/Claude proxy + fallback) |
| `run_ai_task_v2()` | `app.py:1046-1116` | V2 deep synthesis (paragraph-based, no bullets) |
| `build_premium_dossier()` | `agents/content_engine.py` | Minimal fallback content engine (42 lines) |
| `generate_premium_newsletter_v9_2_9()` | `app.py` | Premium HTML template builder |
| `sanitize_article_html()` | `app.py:862-914` | Editorial formatter with dedup + reference scrub |
| `evaluate_content_compliance()` | `app.py:64-109` | Heuristic compliance scoring (v9.2.9 engine) |
| `curate_content_structure()` | `app.py:1588-1602` | Editorial hierarchy template |
| `get_raw_dossier_for_recon()` | `app.py:1605-1646` | Raw snippet collection for audit |

---

## 🔄 Content Pipeline Flow

### V1 Pipeline (AI OFF)
```
1. Google News RSS feed parsed via feedparser
2. Top 10 entries processed (MAX_FEED_ENTRIES=10)
3. Each article scraped via newspaper3k or BS4 fallback
4. Fuzzy dedup via slug normalization (seen_slugs set)
5. Hero image selected (scraped → validated → Vault Matrix fallback)
6. Master dossier assembled (600+ word minimum enforced)
7. sanitize_article_html() formats as editorial HTML
8. generate_premium_newsletter_v9_2_9() wraps in premium template
9. Compliance scored via evaluate_content_compliance()
10. Stored in content_reservoir table
```

### V2 Pipeline (AI ON)
```
1-6. Same as V1 (RSS → scrape → dedup → hero → dossier)
7. AI instruction sent to Gemini/Claude with CIO briefing prompt
8. AI output cleaned (bleach) and wrapped in premium template
9. Compliance scored
10. Stored in content_reservoir table
```

---

## 🛡️ Security & Quality Gates

```python
# Kill Switch Check (app.py:1122-1127)
if get_app_setting('system_killed') == '1':
    logger.warning("[HALT] Content generation blocked: System Kill Switch is ACTIVE.")
    return []
if get_app_setting('division_active_intelligence', '1') == '0':
    logger.warning("[HALT] Content generation blocked: Intelligence Division is INACTIVE.")
    return []
```

### Content Quality Controls:
- **Fuzzy Dedup:** Slug-based title normalization kills duplicate articles
- **Content Guard:** 100-char minimum body length filters trivial snippets
- **Logo Assassin:** Heuristic detection drops favicons/proxy images
- **Hero Image Validation:** HEAD check + 15KB minimum size
- **Compliance Scoring:** Heuristic engine grades content (0-100)
- **Reference Scrubbing:** Strips `[SOURCE:]`, `[FEED SUMMARY:]` annotations
- **Paragraph Dedup:** `dedupe_paragraphs()` normalizes and removes duplicates

---

## 🤖 AI Integration

### Supported Providers:
| Provider | Method | Config |
|----------|--------|--------|
| Google Gemini | `google.generativeai` SDK | `GEMINI_API_KEY` |
| Claude Proxy | HTTP POST to `AI_PROXY_URL` | `AI_PROXY_URL` |
| Local Fallback | `sanitize_article_html()` | No API needed |

### AI Prompt Engineering:
```python
# V1 CIO Briefing Prompt (app.py:1418-1428)
"You are a Chief Intelligence Officer preparing a briefing for the CEO.
Synthesize the provided source material into a series of highly detailed,
magazine-style narrative reports (80-150 words each)..."

# V2 Deep Synthesis Prompt (app.py:1050-1074)
"You are the Editor-in-Chief for a premium newsletter...
REQUIREMENTS: 800-1000 words, no bullet points, no fragmented quotes..."
```

---

## 🗄️ Database Schema

```sql
-- content_reservoir table (app.py:628-637)
CREATE TABLE IF NOT EXISTS content_reservoir (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    niche_topic TEXT,
    finished_newsletter TEXT,
    raw_source_data TEXT,
    is_used INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- legal_reviews table (app.py:638-656)
CREATE TABLE IF NOT EXISTS legal_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER,
    topic TEXT,
    original_title TEXT,
    display_title TEXT,
    source_url TEXT,
    source_domain TEXT,
    image_mode TEXT,
    text_mode TEXT,
    status TEXT,
    auto_approved INTEGER DEFAULT 0,
    compliance_score REAL DEFAULT 0,
    notes TEXT,
    checked_at TEXT,
    approved_at TEXT
);
```

---

## 📅 Timeline & Version History

| Date | Version | Change |
|------|---------|--------|
| 2026-07-01 | v10.0.0-A++ | Deep audit overhaul, A++ CIO briefing prompt, kill switch gates |
| 2026-06-22 | v9.2.9 | Narrative fix, premium newsletter template consolidation |
| 2026-05-20 | v9.2.x | Assistant update patch applied |
| 2026-05-06 | v9.2.0 | FBI Forensic Audit sync, compliance scoring added |
| 2026-05-05 | v7.x | Content engine modularized into agents/ package |
| 2026-05-05 | v6.4 | Structured curation router added |
| 2026-05-05 | v6.1-v6.3 | Sector Studio iterations (sector_studio_v6_*.py) |
| 2026-04-26 | v6.x | Repair and upgrade plan initiated |

---

## 🔑 Configuration (Environment Variables)

| Variable | Default | Purpose |
|----------|---------|---------|
| `GEMINI_API_KEY` | — | Google Gemini API key |
| `GENAI_API_KEY` | — | Alternative Gemini key |
| `GOOGLE_API_KEY` | — | Alternative Google key |
| `AI_PROXY_URL` | — | Claude proxy endpoint |
| `GENAI_DEFAULT_MODEL` | `gemini-1.5-flash` | Default AI model |
| `SILVIUS_USER_AGENT` | Chrome UA string | Crawler identification |
| `SILVIUS_MIN_WORDS` | `300` | Minimum dossier word count |
| `SILVIUS_MAX_FEED_ENTRIES` | `10` | Max RSS entries to process |
| `SILVIUS_MAX_SOURCES` | `7` | Max successful article scrapes |

---

## 📝 Code Snippet — Smart Pipeline Router

```python
# app.py:1560-1585
def smart_pipeline_router(topic):
    """
    Traffic Cop: Routes content generation based on Master AI Switch.
    AI ON  -> V2 Deep Synthesis
    AI OFF -> V1 Autonomous Scraper (Classic)
    """
    try:
        ai_active = is_ai_enabled()
        if ai_active:
            logger.info(f"ROUTER: AI ON -> Routing to V2 Pipeline for topic '{topic}'")
            return generate_article_batch_v2(topic)
        else:
            logger.info(f"ROUTER: AI OFF -> Routing to V1 Autonomous Pipeline for topic '{topic}'")
            return generate_article_batch(topic)
    except Exception as e:
        logger.exception("ROUTER encountered an exception: %s", e)
        try:
            return generate_article_batch(topic)
        except Exception:
            return []
```

---

## 📝 Code Snippet — Reservoir Seeding

```python
# app.py:1674-1709
def seed_reservoir_if_empty(topic):
    # Purge old unused content for this topic
    execute_sql("DELETE FROM content_reservoir WHERE niche_topic = ? AND is_used = 0",
                (topic,), commit=True)
    
    # Generate fresh content via Smart Pipeline Router
    articles = smart_pipeline_router(topic)
    if not articles:
        return False

    full_newsletter_html = ""
    for art in articles:
        full_newsletter_html += art.get('html', '')

    # Persist to reservoir
    execute_sql(
        "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
        (topic, full_newsletter_html), commit=True)
    return True
```

---

## 📈 Grade: B+

| Criteria | Score | Notes |
|----------|-------|-------|
| Content Quality | ✅ A | Multi-source aggregation, dedup, compliance scoring |
| AI Integration | ✅ A- | Dual provider (Gemini + Claude proxy) with local fallback |
| Pipeline Architecture | ✅ A | Clean V1/V2 separation, smart routing |
| Error Handling | ✅ A- | Extensive try/except, graceful degradation |
| Image Selection | ✅ A | Logo Assassin + Vault Matrix + validation chain |
| Code Organization | ⚠️ B | 3,432-line app.py is monolithic; agents/ helps but limited |
| Testing | ⚠️ C+ | No dedicated curation unit tests found |
| Documentation | ⚠️ B | Good inline comments, V2 reference doc exists |

**Overall: B+** — Sophisticated multi-pipeline content engine with strong AI integration and quality controls. Main weakness is the monolithic app.py architecture and lack of dedicated test coverage.

---

## 🔄 Update Log

| Timestamp | Change |
|-----------|--------|
| 2026-07-01 23:21 | Initial log created — full system audit |

---

*This file is a living document. Update whenever curation-related changes are made.*