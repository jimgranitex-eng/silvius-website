#!/usr/bin/env python3
"""Build the 90-article Doomsday Vault.

Usage: python scripts/build_doomsday_vault.py

The script uses the OpenAI Chat Completions API (via `OPENAI_API_KEY`) by default.
Set `OPENAI_MODEL` to your preferred model (default: gpt-3.5-turbo).
It inserts 90 HTML blocks into `content_reservoir` with `niche_topic='Emergency_Vault'` and `is_used=0`.
"""
import os
import time
import json
import datetime
import requests
from sqlalchemy import create_engine, text


def _normalize_database_url(url):
    if not url:
        return 'sqlite:///empire_customers.db'
    if url.startswith('postgres://'):
        return url.replace('postgres://', 'postgresql+psycopg2://', 1)
    if url.startswith('postgresql://'):
        return url.replace('postgresql://', 'postgresql+psycopg2://', 1)
    return url


SYSTEM_PROMPT = (
    "You are a warm, nostalgic columnist writing for a 65+ audience. "
    "Write a 3-paragraph mini-article that takes a fascinating piece of history "
    "(e.g., victory gardens, the invention of the radio, 1950s road trips) and gently ties it into how we live today. "
    "It must feel timeless, comforting, and not outdated. No AI talk. Output strictly as an HTML block (one <h2>, three <p> tags)."
)


def call_openai(prompt_text, model='gpt-3.5-turbo'):
    key = os.environ.get('OPENAI_API_KEY')
    if not key:
        raise RuntimeError('OPENAI_API_KEY not set')
    url = 'https://api.openai.com/v1/chat/completions'
    payload = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': SYSTEM_PROMPT},
            {'role': 'user', 'content': prompt_text},
        ],
        'temperature': 0.7,
        'max_tokens': 600,
    }
    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    if not resp.ok:
        raise RuntimeError(f'OpenAI API error: {resp.status_code} {resp.text}')
    data = resp.json()
    try:
        return data['choices'][0]['message']['content']
    except Exception:
        return str(data)


def ensure_engine():
    raw = os.environ.get('DATABASE_URL', '')
    dburl = _normalize_database_url(raw)
    return create_engine(dburl, future=True)


def build_vault(total=90, batch_size=10, delay=1.0, model=None):
    engine = ensure_engine()
    model = model or os.environ.get('OPENAI_MODEL', 'gpt-3.5-turbo')
    created = 0
    batches = (total + batch_size - 1) // batch_size
    for b in range(batches):
        to_make = min(batch_size, total - created)
        for i in range(to_make):
            idx = created + 1
            user_prompt = f'Create a unique vault article #{idx} of {total} in one HTML block.'
            try:
                html_out = call_openai(user_prompt, model=model)
            except Exception as e:
                print(f'Error generating article #{idx}: {e}')
                time.sleep(2)
                continue

            # Basic sanity: ensure it contains an <h2>
            if '<h2' not in html_out.lower():
                html_out = f"<h2>Vault Brief #{idx}</h2><p>{html_out[:300]}</p><p>Continued.</p><p>End.</p>"

            ts = datetime.datetime.utcnow().isoformat() + 'Z'
            try:
                with engine.begin() as conn:
                    conn.execute(text('''
                        INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                        VALUES (:niche, :raw, :html, 0, :ts)
                    '''), {
                        'niche': 'Emergency_Vault',
                        'raw': 'doomsday_vault',
                        'html': str(html_out),
                        'ts': ts,
                    })
                created += 1
                print(f'Inserted vault article #{created}')
            except Exception as e:
                print(f'Failed to insert article #{idx}: {e}')

            time.sleep(delay)
        # small pause between batches
        time.sleep(max(0.5, delay))

    print(f'Done. Created {created} vault articles.')


if __name__ == '__main__':
    tot = int(os.environ.get('VAULT_TOTAL', '90'))
    bsize = int(os.environ.get('VAULT_BATCH_SIZE', '10'))
    delay = float(os.environ.get('VAULT_DELAY', '1.0'))
    model = os.environ.get('OPENAI_MODEL')
    build_vault(total=tot, batch_size=bsize, delay=delay, model=model)
