from pathlib import Path
import re

p = Path(r"C:\Users\ssjin\silvius-website\app.py")
text = p.read_text(encoding="utf-8")
orig = text

# 1) UA default + max sources
text = text.replace(
    "SILVIUS_USER_AGENT = os.environ.get('SILVIUS_USER_AGENT', 'SilviusBot/1.0 (+https://silvius.world/bot)')",
    "SILVIUS_USER_AGENT = os.environ.get('SILVIUS_USER_AGENT', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36')"
)
if "MAX_SUCCESSFUL_SOURCES" not in text:
    text = text.replace(
        "MAX_FEED_ENTRIES = int(os.environ.get('SILVIUS_MAX_FEED_ENTRIES', '10'))",
        "MAX_FEED_ENTRIES = int(os.environ.get('SILVIUS_MAX_FEED_ENTRIES', '10'))\nMAX_SUCCESSFUL_SOURCES = int(os.environ.get('SILVIUS_MAX_SOURCES', '7'))"
    )

# 2) sanitize clean tags
marker = "import html as _html"
if "Strip source-summary scaffolding tags" not in text:
    text = text.replace(
        marker,
        marker + "\n\n        # Strip source-summary scaffolding tags before formatting\n        article_text = re.sub(r'\\[SOURCE:\\s*.*?\\]|\\[FEED SUMMARY:\\s*.*?\\]', '', str(article_text or ''), flags=re.I | re.S)\n        article_text = re.sub(r'^\\s*---\\s*SOURCE.*$', '', article_text, flags=re.I | re.M)\n        rss_summary = re.sub(r'\\[SOURCE:\\s*.*?\\]|\\[FEED SUMMARY:\\s*.*?\\]', '', str(rss_summary or ''), flags=re.I | re.S)\n        rss_summary = re.sub(r'^\\s*---\\s*SOURCE.*$', '', rss_summary, flags=re.I | re.M)"
    )

# 3) up to 7 successful sources
text = text.replace(
    "# Stop once stitched text reaches long-form target\n                if len(' '.join(collected_texts).split()) >= MIN_DOSSIER_WORDS:\n                    break",
    "# Pull from up to 7 successful sources (minimal rewrite target)\n                if successful_articles >= MAX_SUCCESSFUL_SOURCES:\n                    break"
)

# 4) guarantee >=600 words after loop
if "current_words < 600" not in text:
    text = text.replace(
        "        if not master_dossier_text.strip():\n            return articles",
        "        # Force 600+ words minimum by appending fallback summaries if needed\n        current_words = len(master_dossier_text.split())\n        if current_words < 600:\n            for sec in newsletter_sections:\n                extra = (sec.get('raw_text') or '').strip()\n                if extra:\n                    master_dossier_text += f'\\n\\n{extra}'\n                    current_words = len(master_dossier_text.split())\n                    if current_words >= 600:\n                        break\n\n        if not master_dossier_text.strip():\n            return articles"
    )

if text != orig:
    p.write_text(text, encoding="utf-8")
    print("patched app.py")
else:
    print("no changes")
