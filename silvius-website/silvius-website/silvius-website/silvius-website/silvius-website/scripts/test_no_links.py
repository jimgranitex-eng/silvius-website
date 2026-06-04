import os
import importlib.util
from pathlib import Path

ROOT = Path(r"C:\Users\ssjin\silvius-mainfix")
os.environ['SILVIUS_DB_PATH'] = str(ROOT / 'silvius_data.db')
APP_PATH = ROOT / 'app.py'
OUT_HTML = ROOT / 'scripts' / 'newsletter_preview.html'

spec = importlib.util.spec_from_file_location('silvius_app', APP_PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

html = module.generate_article_batch('Kitchen')[0]
html = module.sanitize_newsletter_html(html)
html = module.move_links_to_bottom(html)

OUT_HTML.write_text(
    '<!doctype html><html><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width,initial-scale=1">'
    '<style>body{background:#0f172a;color:#e2e8f0;font-family:Georgia,serif;padding:20px}.briefing-document{max-width:800px;margin:0 auto}</style>'
    '</head><body>' + html + '</body></html>',
    encoding='utf-8'
)

print('HAS_ANCHOR=', '<a ' in html.lower())
print('HAS_SVG_BASE64=', 'data:image/svg+xml;base64,' in html.lower())
print('PREVIEW_PATH=', OUT_HTML)
