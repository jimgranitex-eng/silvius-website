#!/usr/bin/env python3
"""
Offline Content Factory

Usage examples:
  python scripts/content_factory.py --text-file raw.txt
  cat raw.txt | python scripts/content_factory.py --stdin

This script connects to the same DATABASE_URL as `app.py` and imports
`run_ai_task` so the factory uses the existing dual-engine failover.
It does NOT run the web server.
"""
import os
import sys
import uuid
import argparse
import json
import datetime

try:
    # Ensure project root is on sys.path so local `app.py` is preferred over any
    # installed packages named `app` that might appear earlier on sys.path.
    PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if PROJECT_ROOT not in sys.path:
        sys.path.insert(0, PROJECT_ROOT)
    # Import engine and run_ai_task from the app so we reuse the failover logic
    from app import engine, run_ai_task
except Exception as e:
    print("Failed to import from app.py — ensure this script is run from the project root and that app.py defines `engine` and `run_ai_task`.", e)
    raise


SANITIZER_SYSTEM_PROMPT = (
    "You are a strict legal and brand compliance editor for a senior demographic newsletter. "
    "Review the following text. If it contains political bias, medical advice, financial advice, "
    "copyright infringement risks, or unverified hallucinations, return exactly \"REJECT\". "
    "If it is safe, rewrite it to be purely factual, warm, and engaging. Strip all controversial elements."
)

SLICER_SYSTEM_PROMPT = (
    "Take this article and split it into 3 distinct, bite-sized newsletter editions (Part 1, Part 2, Part 3) "
    "that flow logically over three days. Format each part as strict HTML with an <h2> and <p> tags. "
    "Separate the parts using the delimiter \"|||---|||\"."
)


def sanitize_raw_content(raw_text):
    """Return sanitized text or the exact string 'REJECT'."""
    prompt = f"{raw_text}\n\nReturn either REJECT or the sanitized rewrite."
    try:
        out = run_ai_task(SANITIZER_SYSTEM_PROMPT, prompt)
        if not isinstance(out, str):
            out = str(out)
        out = out.strip()
        if out.upper() == 'REJECT':
            return 'REJECT'
        return out
    except Exception as e:
        print('Sanitizer error:', e)
        raise


def chunk_article_for_delivery(sanitized_text):
    """Return list of 3 HTML parts (strings)."""
    prompt = f"{sanitized_text}\n\nReturn the three parts separated by |||---|||"
    try:
        out = run_ai_task(SLICER_SYSTEM_PROMPT, prompt)
        if not isinstance(out, str):
            out = str(out)
        parts = [p.strip() for p in out.split('|||---|||') if p.strip()]
        # Ensure exactly 3 parts; if not, attempt to split evenly
        if len(parts) != 3:
            # Fallback: naive split by paragraphs
            paras = [p.strip() for p in sanitized_text.split('\n\n') if p.strip()]
            parts = []
            per = max(1, len(paras) // 3)
            for i in range(3):
                chunk = '\n\n'.join(paras[i*per:(i+1)*per]) or (paras[i] if i < len(paras) else '')
                if not chunk:
                    chunk = sanitized_text[:400]
                parts.append(f"<h2>Part {i+1}</h2><p>{chunk}</p>")
        return parts[:3]
    except Exception as e:
        print('Slicer error:', e)
        raise


def insert_parts_into_reservoir(parts, niche_topic='General'):
    """Insert parts into `content_reservoir` with is_used = 0 and tag a sequence_id in raw_source_data."""
    sequence_id = str(uuid.uuid4())
    now = datetime.datetime.utcnow().isoformat() + 'Z'
    inserted = []
    try:
        with engine.begin() as conn:
            for idx, part in enumerate(parts, start=1):
                raw_meta = json.dumps({'sequence_id': sequence_id, 'part_index': idx})
                conn.execute(
                    """
                    INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                    VALUES (:niche, :raw, :html, 0, :ts)
                    """,
                    {'niche': niche_topic, 'raw': raw_meta, 'html': part, 'ts': now}
                )
                inserted.append({'sequence_id': sequence_id, 'part_index': idx})
    except Exception as e:
        print('DB insert error:', e)
        raise
    return inserted


def process_text(raw_text, niche_topic='General'):
    print('Sanitizing...')
    sanitized = sanitize_raw_content(raw_text)
    if sanitized == 'REJECT':
        print('Content rejected by sanitizer.')
        return {'status': 'rejected'}
    print('Chunking...')
    parts = chunk_article_for_delivery(sanitized)
    print(f'Inserting {len(parts)} parts into reservoir...')
    inserted = insert_parts_into_reservoir(parts, niche_topic=niche_topic)
    return {'status': 'inserted', 'sequence_id': inserted[0]['sequence_id'] if inserted else None, 'count': len(inserted)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--text-file', help='Path to raw text file to process')
    parser.add_argument('--stdin', action='store_true', help='Read raw text from stdin')
    parser.add_argument('--niche', default='General', help='Niche topic for reservoir rows')
    args = parser.parse_args()

    if args.text_file:
        with open(args.text_file, 'r', encoding='utf-8') as f:
            raw = f.read()
    elif args.stdin:
        raw = sys.stdin.read()
    else:
        print('No input provided. Use --text-file or --stdin')
        return 1

    res = process_text(raw, niche_topic=args.niche)
    print('Result:', json.dumps(res, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
