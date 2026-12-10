import os
import re
import datetime
from sqlalchemy import create_engine, text
import requests


def get_engine():
    db_url = os.environ.get('DATABASE_URL', 'sqlite:///empire_customers.db')
    if db_url.startswith('postgres://'):
        db_url = db_url.replace('postgres://', 'postgresql://', 1)
    return create_engine(db_url, future=True)


def ensure_stockpile_table(engine):
    with engine.begin() as conn:
        if engine.dialect.name == 'sqlite':
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS timeless_stockpile (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    historical_content TEXT,
                    is_used INTEGER DEFAULT 0
                )
            '''))
        else:
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS timeless_stockpile (
                    id SERIAL PRIMARY KEY,
                    historical_content TEXT,
                    is_used BOOLEAN DEFAULT FALSE
                )
            '''))


def _prompt_for_writer():
    return (
        "You are a charming 1920s newspaper columnist writing a 'Timeless Tidbits' feature. "
        "Write 30 unique, pleasant, factual 3-paragraph pieces of historical context or fascinating trivia "
        "(e.g., how the first microwave worked, etiquette of 19th-century letter writing, the history of sourdough). "
        "Strict Rules: No AI mentions, no selling, only pleasant context. "
        "Output purely as 30 <article>...</article> HTML blocks. "
        "Each <article> must contain exactly one <h2> title and exactly three <p> paragraphs. "
        "Do not include markdown fences, numbering, commentary, or wrapping document tags."
    )


def call_claude(prompt_text):
    api_key = (os.environ.get('ANTHROPIC_API_KEY') or '').strip()
    if not api_key:
        raise RuntimeError('ANTHROPIC_API_KEY not configured')
    model = os.environ.get('ANTHROPIC_MODEL', 'claude-3-5-sonnet-latest')
    resp = requests.post(
        'https://api.anthropic.com/v1/messages',
        headers={
            'x-api-key': api_key,
            'anthropic-version': '2023-06-01',
            'content-type': 'application/json',
        },
        json={
            'model': model,
            'max_tokens': 8000,
            'temperature': 0.7,
            'messages': [{'role': 'user', 'content': prompt_text}],
        },
        timeout=90,
    )
    if not resp.ok:
        raise RuntimeError(f'Claude request failed: {resp.status_code} {resp.text[:300]}')
    data = resp.json()
    parts = data.get('content') or []
    text_chunks = []
    for part in parts:
        if isinstance(part, dict) and part.get('type') == 'text':
            text_chunks.append(part.get('text') or '')
    return '\n'.join(text_chunks).strip()


def call_openai(prompt_text):
    api_key = (os.environ.get('OPENAI_API_KEY') or '').strip()
    if not api_key:
        raise RuntimeError('OPENAI_API_KEY not configured')
    model = os.environ.get('OPENAI_MODEL', 'gpt-4o-mini')
    resp = requests.post(
        'https://api.openai.com/v1/chat/completions',
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        json={
            'model': model,
            'temperature': 0.7,
            'messages': [
                {'role': 'system', 'content': 'You are a meticulous historical feature writer.'},
                {'role': 'user', 'content': prompt_text},
            ],
        },
        timeout=90,
    )
    if not resp.ok:
        raise RuntimeError(f'OpenAI request failed: {resp.status_code} {resp.text[:300]}')
    data = resp.json()
    try:
        return (data['choices'][0]['message']['content'] or '').strip()
    except Exception as exc:
        raise RuntimeError(f'Unexpected OpenAI response shape: {exc}')


def generate_articles_html():
    prompt_text = _prompt_for_writer()
    errors = []

    if (os.environ.get('ANTHROPIC_API_KEY') or '').strip():
        try:
            return call_claude(prompt_text), 'claude'
        except Exception as exc:
            errors.append(f'Claude failed: {exc}')

    if (os.environ.get('OPENAI_API_KEY') or '').strip():
        try:
            return call_openai(prompt_text), 'openai'
        except Exception as exc:
            errors.append(f'OpenAI failed: {exc}')

    raise RuntimeError('No usable AI provider. ' + '; '.join(errors))


def extract_articles(raw_text):
    blocks = re.findall(r'<article\b[^>]*>.*?</article>', raw_text or '', flags=re.I | re.S)
    cleaned = [b.strip() for b in blocks if b and b.strip()]
    # De-duplicate while preserving order
    seen = set()
    unique = []
    for b in cleaned:
        key = re.sub(r'\s+', ' ', b).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(b)
    return unique


def insert_stockpile(engine, articles):
    # CC-7 (2026-12-10): stockpile pieces are an INVENTED class
    # (reservoir_policy.INVENTED_STOCKPILE). Each block is stamped
    # with the invented-stockpile marker comment at insert so any
    # later serve path classifies and labels it, and the paid-tier
    # gate excludes it. The timeless_stockpile table has no source
    # column — the marker in the content is the label of record.
    if not articles:
        return 0
    with engine.begin() as conn:
        for html_block in articles:
            if 'silvius-source-kind' not in html_block:
                html_block = html_block + '\n<!-- silvius-source-kind: invented-stockpile -->'
            conn.execute(
                text('INSERT INTO timeless_stockpile (historical_content, is_used) VALUES (:h, :used)'),
                {'h': html_block, 'used': 0},
            )
    return len(articles)


def main():
    engine = get_engine()
    ensure_stockpile_table(engine)

    raw, provider = generate_articles_html()
    articles = extract_articles(raw)
    if len(articles) < 30:
        raise RuntimeError(f'Expected 30 <article> blocks but got {len(articles)} from {provider}')

    # Keep the first 30 distinct pieces exactly as requested.
    selected = articles[:30]
    inserted = insert_stockpile(engine, selected)

    stamp = datetime.datetime.utcnow().isoformat() + 'Z'
    print(f'[{stamp}] provider={provider} parsed={len(articles)} inserted={inserted}')


if __name__ == '__main__':
    main()
