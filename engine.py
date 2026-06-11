import markdown
import re
from jinja2 import Template

SOURCE_MAP = {
    "Los Angeles Times": "https://www.latimes.com",
    "Vogue": "https://www.vogue.com",
    "The New York Times": "https://www.nytimes.com",
    "CNN": "https://www.cnn.com",
    "Yahoo Lifestyle Canada": "https://ca.style.yahoo.com",
    "Andscape": "https://andscape.com",
    "Good Morning America": "https://www.goodmorningamerica.com",
}

def _linkify_sources(html_content):
    """Wraps known source names in styled <a> tags."""
    for source, url in SOURCE_MAP.items():
        if source in html_content:
            pattern = re.escape(source)
            replacement = f'<a href="{url}" class="source-link" target="_blank">{source}</a>'
            html_content = re.sub(pattern, replacement, html_content)
    return html_content

def generate_newsletter(md_path, template_path):
    with open(md_path, 'r') as f:
        md_raw = f.read()
    
    # Convert MD to HTML
    html_body = markdown.markdown(md_raw)
    
    # Apply Linkification
    processed_content = _linkify_sources(html_body)
    
    with open(template_path, 'r') as f:
        template = Template(f.read())
        
    return template.render(
        content=processed_content,
        title="The Weekly Tech Sync",
        engine_version="v9.2.0-FBI-FORENSIC-AUDIT | 2026-06-12T14:30:00Z | ALL_SYNCED+UPDATED_EVERYWHERE+RECOVERY_READY",
        date="2026-06-12T14:30:00Z"
    )
