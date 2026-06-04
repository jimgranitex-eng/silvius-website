# 🔍 INVESTIGATION REPORT
## File: `app.py` — Present (v1) vs Past (v2)
## Date: 2026-05-13 | No edits made to any live code

---

## COMMIT TIMELINE (most recent → oldest)

```
32884f2  HEAD / origin/main / origin/render  ← YOU ARE HERE
5e22877  fix 1
2727057  ⚠️ fix: remove merge corruption — 153 LINES DELETED, 0 INSERTED ← THE WIPE POINT
b548307  chore: trigger Render redeploy (sync) 2026-05-13
ac8156f  recover Dead newsletter blank recovery
605f02f  25
4549845  ✅ feat: premium raw builder v4 - Food Sector  ← LAST GOOD PREMIUM BUILDER
84c4d1d  13
6269718  Final Ready-to-Paste Version (Food Sector Style)
0b999e5  x
aa3816a  chore: reset app.py to origin/main clean baseline
0232545  chore: restore app.py from origin/main to fix merge corruption
be344ad  Merge origin/main into local workspace
...
ad5aee2  (main branch) fix: Domain Assassin — last fully stable baseline ← STABLE REFERENCE
```

---

## THE WIPE EVENT — WHAT HAPPENED

**Commit `2727057`** is the source of the problem.

- Message: `"fix: remove merge corruption from app.py - strip misplaced else block from imports, clear all conflict markers, py_compile verified clean"`
- Lines added: **0**
- Lines deleted: **153**
- Net effect: **The entire premium non-AI builder else-block was deleted**

The "merge corruption" that was being "fixed" included real merge conflict markers (`<<<<<<<`, `=======`, `>>>>>>>`), but those conflict markers were wrapping the actual working premium builder code. When the conflict was resolved by deleting everything inside, the premium builder went with it.

---

## V1: PRESENT STATE (HEAD = 32884f2)

### Globals at top of app.py
```
❌ BASE_DIR  — NOT DEFINED before use
❌ DB_PATH   — NOT DEFINED before use
❌ logger    — NOT DEFINED before use
```
These appear later in the file (from the ad5aee2 main branch code) but come AFTER the function definitions and schema verification call at module load time.

### Current non-AI else block (lines ~1000-1001)
```python
else:
    logger_local.info("[ENGINE] AI Curation OFF. Routing to Raw Extract Parser.")
    # BUILD MAGAZINE SKELETON (Adaptive Engine - Deployed)
    import html
    import re
    import requests
    # ... (old style extract builder — no clean paragraphs, no cards, no operator bonus)
```
This is the OLD extract parser, not the premium v4 builder. It produces:
- No executive summary card
- No secondary intelligence cards
- No operator bonus section
- No `#00ffc3` teal styling
- Uses `display_image` logic directly without `extract_clean_paragraphs`

---

## V2: PAST STATE — LAST KNOWN WORKING PREMIUM BUILDER
### Source: deleted by commit `2727057`, last present in commit `ac8156f`/`4549845`

### Globals that existed in stable main (ad5aee2)
```python
# --- App & Logging -------------------------------------------------
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(BASE_DIR, 'empire_customers.db')
```
✅ These were correctly positioned BEFORE any function calls or schema verification.

### Past non-AI else block (deleted by 2727057)
```python
else:
    logger_local.info("[ENGINE] AI Curation OFF. Enhanced Raw Magazine Builder active.")

    newsletter_html = ""
    processed_count = 0
    image_rejected_count = 0

    # Helper to clean paragraphs (use global _BeautifulSoup if available)
    def extract_clean_paragraphs(raw_text):
        if not raw_text:
            return []
        try:
            if _BeautifulSoup:
                soup = _BeautifulSoup(raw_text, 'html.parser')
            else:
                from bs4 import BeautifulSoup as _LocalBS
                soup = _LocalBS(raw_text, 'html.parser')
        except Exception:
            try:
                from bs4 import BeautifulSoup as _LocalBS
                soup = _LocalBS(raw_text, 'html.parser')
            except Exception:
                import re as _re
                text = _re.sub(r'<[^>]+>', '', str(raw_text))
                paras = [p.strip() for p in text.split('\n') if len(p.strip()) > 40]
                return paras[:12]
        text = soup.get_text(separator='\n')
        paragraphs = [p.strip() for p in text.split('\n') if len(p.strip()) > 40]
        return paragraphs[:12]

    # Primary Dossier - Executive Summary style
    if newsletter_sections:
        primary = newsletter_sections[0]
        primary['clean_paragraphs'] = extract_clean_paragraphs(primary.get('raw_text', ''))
        display_image, _ = validate_and_select_image(primary.get('image'), topic=topic)
        key_signal = the_gold_sieve(primary['clean_paragraphs']) if primary['clean_paragraphs'] else "Significant developments reported."

        primary_html = f"""
        <div class="primary-dossier" style="margin-bottom: 40px;">
            <h1 style="color:#00ffc3; font-size: 28px;">{primary['title']}</h1>
            {f'<img src="{display_image}" alt="Hero" style="max-width:100%; border-radius:12px; margin:20px 0 25px;">' if display_image else ''}
            <div class="executive-summary" style="background:#1a2634; padding:24px; border-radius:8px; border-left:5px solid #00ffc3;">
                <h2 style="margin-top:0;">Executive Intelligence Summary</h2>
                <p><strong>Key Signal:</strong> {key_signal}</p>
                <p>{' '.join(primary['clean_paragraphs'][:4])}</p>
            </div>
            <div style="margin-top:25px; line-height:1.7;">
                {' '.join(primary['clean_paragraphs'][4:10])}
            </div>
        </div>
        """
        newsletter_html += primary_html
        processed_count += 1

    # Secondary Intelligence Cards
    if len(newsletter_sections) > 1:
        newsletter_html += '<h2 style="color:#00ffc3; margin:40px 0 20px;">Additional Sector Signals</h2><div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(300px,1fr)); gap:20px;">'
        for article in newsletter_sections[1:4]:
            article['clean_paragraphs'] = extract_clean_paragraphs(article.get('raw_text', ''))
            sec_img, _ = validate_and_select_image(article.get('image'), topic=topic)
            clean_snippet = ' '.join(article['clean_paragraphs'][:5])[:550] + '...' if article['clean_paragraphs'] else ''
            card = f"""
            <div class="intel-card" style="background:#16202d; padding:20px; border-radius:10px;">
                {f'<img src="{sec_img}" style="width:100%; border-radius:8px; margin-bottom:15px;">' if sec_img else ''}
                <h3 style="margin:0 0 12px;">{article['title']}</h3>
                <p style="line-height:1.6; color:#ccc;">{clean_snippet}</p>
            </div>
            """
            newsletter_html += card
            processed_count += 1
        newsletter_html += '</div>'

    # Operator Bonus / Actionable Intel
    newsletter_html += f"""
    <div class="operator-bonus" style="background:#1f2a3c; padding:28px; border-radius:12px; margin:40px 0; border:1px solid #334455;">
        <h2 style="color:#00ffc3;">🔍 Operator Intel Brief</h2>
        <p><strong>Actionable Takeaway:</strong> {topic} sector shows continued momentum. Focus on premium positioning, renovation trends, and consumer sentiment shifts.</p>
        <div style="background:#0f1824; padding:16px; border-radius:6px; margin-top:16px;">
            <strong>Watch List:</strong> Major project announcements • Regulatory moves • High-end consumer behavior
        </div>
    </div>
    """

    finished_newsletter = f"""
    <div class="silvius-briefing" style="font-family: system-ui, Arial, sans-serif; max-width: 680px; margin:0 auto; color:#e0e0e0; line-height:1.65;">
        <h1 style="text-align:center; color:#00ffc3;">Master Intelligence Briefing: {topic}</h1>
        {newsletter_html}
        <p style="text-align:center; color:#666; margin-top:50px; font-size:14px;">
            Intelligence assembled from verified open sources • For authorized recipients only
        </p>
    </div>
    """

    logger.info(f"Enhanced Magazine Builder: Processed={processed_count} articles")
    clean_html = finished_newsletter
```

---

## WHAT THE WIPE BROKE — ITEMIZED

| Feature | Before wipe (4549845) | After wipe (HEAD 32884f2) | Status |
|---|---|---|---|
| `logger` defined at top | ✅ Yes | ❌ No (too late) | 🔴 BROKEN |
| `BASE_DIR` defined at top | ✅ Yes | ❌ No (too late) | 🔴 BROKEN |
| `DB_PATH` from env or default | ✅ Yes (env-aware) | ❌ No (too late) | 🔴 BROKEN |
| App imports without crash | ✅ Yes | ❌ No | 🔴 BROKEN |
| Premium builder: `extract_clean_paragraphs` | ✅ Present | ❌ Gone | 🔴 MISSING |
| Premium builder: Executive Summary card | ✅ Present | ❌ Gone | 🔴 MISSING |
| Premium builder: Secondary cards grid | ✅ Present | ❌ Gone | 🔴 MISSING |
| Premium builder: Operator Bonus section | ✅ Present | ❌ Gone | 🔴 MISSING |
| `clean_html = finished_newsletter` assignment | ✅ Present | ❌ Gone | 🔴 MISSING |
| Image: `validate_and_select_image` used | ✅ Used in both cards | ⚠️ Used but in old path | 🟡 DEGRADED |
| Vault fallback images | ✅ Via selection chain | ✅ Still exists | 🟢 OK |
| Delivery route `/start-trial` | ✅ Works if startup succeeds | ❌ Blocked by crash | 🔴 BROKEN |
| Admin panel routes | ✅ Work if startup succeeds | ❌ Blocked by crash | 🔴 BROKEN |
| `/api/admin/purge-reservoir` | ✅ Present | ✅ Present | 🟢 OK |
| `/api/cron/trigger` | ✅ Present | ✅ Present | 🟢 OK |
| Template `newsletter_premium.html` | ✅ Present | ✅ Present | 🟢 OK |
| Template `vip_portal.html` | ✅ Present | ✅ Present | 🟢 OK |

---

## DELIVERY SYSTEM STATUS (chain)

```
signup → /start-trial
         ↓
         subscriber insert (DB)
         ↓
         _enqueue_trial_activation (thread)
         ↓
         pull content_reservoir (unused row)
         ↓  [if empty → seed_reservoir_if_empty]
             ↓
             generate_article_batch(topic)
             ↓
             RSS feed → scrape → image select → format
             ↓
             [BROKEN: else: branch now uses old builder, not premium v4]
             ↓
         render newsletter_premium.html with main_content
         ↓
         delivery_agent_send → Resend API / HTTP / simulation
         ↓
         log to delivery_logs
```

Current chain break: **startup crash** → **Resend send never executes** → **shows old/fallback behavior**

---

## ADMIN PANEL RELATIONSHIP

Admin panel reads from the same DB. It shows:
- `content_reservoir` row count
- `subscribers` count
- `delivery_logs` entries

If startup is broken:
- Gunicorn workers restart on crash
- Old release may still be served from cached container
- Admin reads can return stale or zero counts

All admin routes are intact in the file. The break is purely startup-level.

---

## YOUR OPTIONS

### Option A — Apply the "safe fix block" (fastest path to green deploy)
- Insert globals at top of `app.py` (env-aware `DB_PATH`, logger, BASE_DIR).
- Replace non-AI else block with recovered premium builder (from this report).
- Run `python -m py_compile app.py` and `python -c "import app; print('ok')"`.
- Commit + push to main/render.
- Purge reservoir, trigger cron, watch Render logs.

**Risk:** Low, if DB_PATH env var is set correctly on Render.

### Option B — Restore from commit `ad5aee2` (stable main branch baseline)
- `git checkout ad5aee2 -- app.py`
- This restores the last fully working globals + base structure.
- Then selectively re-add only the premium builder else-block from this report.
- Compile, test, push.

**Risk:** Very low. This is the cleanest approach.

### Option C — Cherry-pick `4549845` (the premium builder commit) on top of stable baseline
- `git checkout ad5aee2 -- app.py`
- Manually apply premium builder block from this report's V2 section.
- Compile, push.

**Risk:** Very low.

---

## NO EDITS WERE MADE TO ANY LIVE FILES
This report file was created for reference only.
All code shown here is sourced from git history.
Your current `app.py` and all other files remain unchanged.
