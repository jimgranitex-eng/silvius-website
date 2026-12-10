#!/usr/bin/env python3
"""CC-3 — Scannable verify code (Fix Wave 3, Leg 10, 2026-12-10).

THE GAP (CODE-CONTENT-AUDIT CC-3): no scannable code existed — nothing
on the delivered piece (or in the image bytes) resolved to the
registry. James's numbering law: the code EQUALS the content — scan
it, and it resolves to that exact piece.

DESIGN (closes cleanly against the existing registry, so it is built,
not just designed):
  * The code is the piece's global issue number, SLV-ISSUE-####,
    already minted by customer_crm.register_piece_issue and bound to
    exactly one asset_id (SLV-A-######) in the piece_issues registry.
    No new numbering scheme is introduced.
  * The scannable form is a verify URL:
        <BASE_URL>/verify/SLV-ISSUE-0042
    printed on the piece as part of the CC-2 stamp line (see
    stamp_line_with_verify). A phone camera reads the URL directly;
    the plain-text code next to it is the human fallback — typing the
    same URL/code by hand resolves identically. (A QR bitmap is a
    rendering of this same URL; no QR library is vendored, and the
    URL form needs none — the code that resolves is the URL/code
    itself, not the pixels.)
  * Resolution (blueprints/verify.py) returns ONLY registry facts:
    issue number, asset id, subject, release timestamp/channel,
    recipient count, and the asset's forensic fingerprints (text
    SHA-256 key, image SHA-256 / dHash, reservoir id, status).
    It NEVER returns recipient identities, emails, or content bodies
    beyond the registered subject/title — the registry record is the
    proof, and a scanner is not a subscriber.
  * Binding check: a caller may pass ?asset=SLV-A-######; if it does
    not match the asset the issue number was minted for, resolution
    FAILS (409) — a copied code cannot be re-pointed at other
    content. That mismatch failure is what makes the code equal the
    content rather than sit next to it.

All functions take a sqlite3 connection, house discipline (no app
imports at module level).
"""
import re

_CODE_RE = re.compile(r'^\s*SLV-ISSUE-(\d{1,10})\s*$', re.I)
_ASSET_RE = re.compile(r'^\s*(SLV-A-\d+)\s*$', re.I)


def parse_verify_code(raw):
    """Parse 'SLV-ISSUE-0042' (any case, padded zeros optional in the
    digits) -> int issue_no, or None if the string is not a verify
    code. Bare digits are NOT accepted: the prefix is part of the
    code."""
    if raw is None:
        return None
    m = _CODE_RE.match(str(raw))
    if not m:
        return None
    return int(m.group(1))


def format_verify_code(issue_no):
    return f'SLV-ISSUE-{int(issue_no):04d}'


def verify_url(base_url, issue_no):
    """The scannable URL for a piece's issue number."""
    base = (base_url or 'https://silvius.world').rstrip('/')
    return f'{base}/verify/{format_verify_code(issue_no)}'


def stamp_line_with_verify(stamp, base_url):
    """The CC-2 stamp line plus the CC-3 verify URL — the form that
    is printed on the piece at the send choke points."""
    import customer_crm as crm
    line = crm.render_stamp_line(stamp)
    try:
        issue_no = int(str(stamp.get('issue_no', '')).rsplit('-', 1)[-1])
    except Exception:
        return line
    return f"{line} · Verify: {verify_url(base_url, issue_no)}"


def resolve_verify(conn, raw_code, asset_id=None):
    """Resolve a verify code against the registries.

    Returns (status, payload):
      ('ok', {...registry record...})
      ('not_found', {...})   — no such issue in piece_issues
      ('invalid', {...})     — not a verify code at all
      ('mismatch', {...})    — asset= supplied but is not the asset
                               this issue number was minted for
    Read-only: this function never writes to the book.
    """
    issue_no = parse_verify_code(raw_code)
    if issue_no is None:
        return 'invalid', {'error': 'not a Silvius verify code',
                           'code': raw_code}
    import customer_crm as crm
    crm.ensure_tables(conn)
    row = conn.execute(
        "SELECT issue_no, asset_id, subject, released_at,"
        " release_channel, recipient_count FROM piece_issues"
        " WHERE issue_no = ?", (issue_no,)).fetchone()
    if row is None:
        return 'not_found', {'error': 'no such issue in the registry',
                             'code': format_verify_code(issue_no)}
    if isinstance(row, dict):
        rec = row
    else:
        rec = {'issue_no': row[0], 'asset_id': row[1], 'subject': row[2],
               'released_at': row[3], 'release_channel': row[4],
               'recipient_count': row[5]}
    if asset_id:
        m = _ASSET_RE.match(str(asset_id))
        supplied = m.group(1).upper() if m else str(asset_id).strip()
        if supplied != str(rec['asset_id']).upper():
            return 'mismatch', {
                'error': 'asset does not match this issue code',
                'code': format_verify_code(issue_no),
                'supplied_asset': supplied}
    payload = {
        'verified': True,
        'code': format_verify_code(rec['issue_no']),
        'issue_no': format_verify_code(rec['issue_no']),
        'asset_id': rec['asset_id'],
        'subject': rec['subject'],
        'released_at': rec['released_at'],
        'release_channel': rec['release_channel'],
        'recipient_count': rec['recipient_count'],
        'asset': None,
    }
    # Forensic fingerprints from the asset registry — the content
    # binding. Absent registry row is reported, never invented.
    try:
        import asset_registry as ar
        ar.ensure_tables(conn)
        asset = ar.get_asset(conn, rec['asset_id'])
        if asset:
            payload['asset'] = {
                'asset_id': asset.get('asset_id'),
                'kind': asset.get('kind'),
                'reservoir_id': asset.get('reservoir_id'),
                'topic': asset.get('topic'),
                'title': asset.get('title'),
                'status': asset.get('status'),
                'text_sha256': asset.get('text_key'),
                'text_words': asset.get('text_words'),
                'image_ref': asset.get('image_ref'),
                'image_sha256': asset.get('image_sha256'),
                'image_dhash': asset.get('image_dhash'),
                'issued_at': asset.get('issued_at'),
            }
    except Exception:
        payload['asset'] = None
    return 'ok', payload


def render_verify_page(payload):
    """Small standalone verification page (house style, no PII)."""
    import html as _html
    e = _html.escape
    asset = payload.get('asset') or {}
    rows = [
        ('Verify code', payload.get('code')),
        ('Asset', payload.get('asset_id')),
        ('Subject', payload.get('subject') or asset.get('title')),
        ('Topic', asset.get('topic')),
        ('Released', payload.get('released_at')),
        ('Channel', payload.get('release_channel')),
        ('Recipients served', payload.get('recipient_count')),
        ('Text fingerprint (SHA-256)', asset.get('text_sha256')),
        ('Image fingerprint (SHA-256)', asset.get('image_sha256')),
        ('Image perceptual hash', asset.get('image_dhash')),
        ('Reservoir row', asset.get('reservoir_id')),
        ('Asset status', asset.get('status')),
    ]
    body = ''.join(
        f'<tr><th style="text-align:left;padding:4px 12px 4px 0">'
        f'{e(str(k))}</th><td>{e(str(v))}</td></tr>'
        for k, v in rows if v is not None)
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<title>Silvius — Verify an issue</title></head>'
        '<body style="font-family:Georgia,serif;max-width:640px;'
        'margin:40px auto;padding:0 16px;color:#1a1a1a">'
        '<h1>Verified Silvius issue</h1>'
        '<p>This code is bound to exactly one registered piece. '
        'The fingerprints below are the content itself: if the '
        'piece in your hands hashes differently, it is not this '
        'issue.</p>'
        f'<table>{body}</table>'
        '</body></html>')
