#!/usr/bin/env python3
"""Per-issue customer grading — James's order (2026-12-10 01:52 ET).

THE FEATURE (from James's ORIGINAL code, lost when v3 was wiped and
rewritten): every newsletter a customer receives carries a review of
the letter ITSELF. Not a like button — the customer chooses whether
he liked it, leaves a STAR rating, and leaves a COMMENT. The grade is
the truth about the customer: 90 days of graded issues tell the house
how he likes it written (style / nomenclature / curation order),
whether he likes the photos, and his length/density preferences —
and day 93's letter is then served in his shape. James called it
"probably one of the most valuable assets we're going to get — a
retaining customer asset."

WHAT THIS MODULE ADDS
  1. issue_grades — one grade per customer per issue (re-grading
     UPDATES, never duplicates). Each grade is tied by a signed token
     to the exact customer (SLV-C), the exact piece (SLV-ISSUE +
     asset), and the delivery record — a grade is only accepted for
     a piece this customer was actually delivered (asset_activity
     'delivered' row, subscriber_issues row, or user_vault row).
  2. The rating block — a movable HTML component injected into the
     outgoing piece at the send choke point (placement is a setting:
     'bottom' is James's starting candidate; 'top' and an 'ab' split
     exist so customer testing can decide, per his ruling that
     placement is a testing question). Email holds no forms, so the
     block's star/like links carry the token to the grading page;
     a one-tap star/like records on landing, the comment + tags are
     written on the same page and update the same grade row.
  3. Structured signals — one-tap tags for the dimensions James
     named (too technical · too long · too short · too much spacing ·
     photo liked / didn't like · style liked / not for me), alongside
     the free comment (card-guarded before storage, like all CRM
     free text — digits never persist).
  4. customer_preferences — the rolling per-customer profile computed
     from his grades: photo affinity + target photo count, length
     band, style signals, tag counts, recent comment themes. Stored
     on the retention record (readable via customer_crm.customer_
     history) and read at serve time via serve_adjustments() — the
     beat/curation hook (photo count + length band are mechanical
     today in the per-recipient render path).
  5. issue_ratings SUPERSEDED — the legacy table (email, article_id,
     rating; schema-only in the tree, its /api/rate-issue route long
     gone) cannot carry liked/comment/tags/issue/customer/delivery
     ties. issue_grades is the system of record; migrate_legacy_
     ratings() folds the old rows in one-way (stars preserved), and
     the blueprint's /api/rate-issue compatibility route writes new
     grades here (mirroring the star back to the legacy row).

REWARDS ARE NOT BUILT HERE. James ruled rewards (points toward a
gift card / Amazon card) a LATER phase — design note only, in
ISSUE-GRADING-2026-12-10.md. No points balances exist in this module.

All functions take a DBAPI connection (sqlite3), same discipline as
customer_crm.py — no app imports, safe for standalone scripts.
Timestamps are ISO-8601 UTC unless a caller passes its own.
"""

import base64
import hashlib
import hmac
import json
import re
import sqlite3

import customer_crm as crm

# The dimensions James named (2026-12-10 01:52 ET), verbatim in spirit:
# "too technical" · "too lengthy" · "way too short" · "too much
# spacing" · "you always put a photo and I don't like it" · photo
# liked · the style / nomenclature of the writing, liked or not.
TAGS = {
    'too_technical': 'Too technical',
    'too_long': 'Too long',
    'too_short': 'Too short',
    'too_much_spacing': 'Too much spacing',
    'photo_disliked': "Photo — didn't like",
    'photo_liked': 'Photo — liked',
    'style_liked': 'Writing style — liked',
    'style_disliked': 'Writing style — not for me',
}

# Comment-theme buckets: keyword scan over the customer's own words,
# so the profile carries what he TALKS about, not only what he taps.
_THEME_KEYWORDS = {
    'photo': ('photo', 'picture', 'image', 'photograph'),
    'length': ('long', 'lengthy', 'short', 'brief', 'wordy'),
    'technical': ('technical', 'jargon', 'complex', 'complicated'),
    'spacing': ('spacing', 'spread out', 'spacey', 'cramped'),
    'style': ('style', 'writing', 'written', 'tone', 'voice', 'words'),
}

_TABLES = [
    """CREATE TABLE IF NOT EXISTS issue_grades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subscriber_id INTEGER,
        customer_no TEXT,
        email TEXT,
        asset_id TEXT,
        article_id INTEGER,
        issue_no INTEGER,
        delivery_log_id INTEGER,
        liked INTEGER,
        stars INTEGER,
        comment TEXT,
        tags TEXT,
        source TEXT NOT NULL DEFAULT 'email_link',
        piece_words INTEGER,
        piece_photos INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS customer_preferences (
        subscriber_id INTEGER PRIMARY KEY,
        customer_no TEXT,
        grades_count INTEGER NOT NULL DEFAULT 0,
        avg_stars REAL,
        like_ratio REAL,
        photo_affinity REAL NOT NULL DEFAULT 0,
        length_band TEXT NOT NULL DEFAULT 'standard',
        target_photo_count INTEGER NOT NULL DEFAULT 2,
        tag_counts TEXT,
        comment_themes TEXT,
        updated_at TEXT
    )""",
    # One grade per customer per issue — enforced at the storage
    # layer too (asset-keyed and article-keyed identities are
    # distinct namespaces; legacy email-keyed rows a third).
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_grades_sub_asset
       ON issue_grades(subscriber_id, asset_id)
       WHERE asset_id IS NOT NULL AND subscriber_id IS NOT NULL""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_grades_sub_article
       ON issue_grades(subscriber_id, article_id)
       WHERE article_id IS NOT NULL AND asset_id IS NULL
         AND subscriber_id IS NOT NULL""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_grades_email_article
       ON issue_grades(email, article_id)
       WHERE article_id IS NOT NULL AND subscriber_id IS NULL""",
]


def ensure_tables(conn):
    """Create this module's tables + indexes. Idempotent."""
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    conn.commit()


# ---------------------------------------------------------------------
# Grade tokens — the delivery tie in the customer's hand
# ---------------------------------------------------------------------
# Signed like the house's unsubscribe tokens (HMAC over a payload
# that carries no editable identity) and NON-EXPIRING: a grade link
# in a 90-day-old issue must still work, exactly as an unsubscribe
# link must. The payload binds subscriber + piece (asset and/or
# reservoir article) + email; record_grade re-verifies against the
# delivery record before accepting anything.

def make_grade_token(secret, subscriber_id=None, email=None,
                     asset_id=None, article_id=None):
    payload = {'v': 1, 'sid': subscriber_id, 'em': email,
               'as': asset_id, 'ar': article_id}
    body = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(',', ':'), sort_keys=True)
        .encode('utf-8')).decode('utf-8')
    sig = hmac.new(str(secret).encode('utf-8'),
                   ('grade|' + body).encode('utf-8'),
                   hashlib.sha256).hexdigest()[:32]
    return f'{body}.{sig}'


def verify_grade_token(secret, token):
    """Return the token payload dict, or None if the token is
    malformed or the signature does not match."""
    try:
        body, sig = str(token).rsplit('.', 1)
        expected = hmac.new(str(secret).encode('utf-8'),
                            ('grade|' + body).encode('utf-8'),
                            hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(
            body.encode('utf-8')).decode('utf-8'))
        if payload.get('v') != 1:
            return None
        return payload
    except Exception:
        return None


# ---------------------------------------------------------------------
# Delivery proof — you can only grade what you were sent
# ---------------------------------------------------------------------

def _table_cols(conn, table):
    try:
        return {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
    except sqlite3.Error:
        return set()


def delivery_proof(conn, email, asset_id=None, article_id=None):
    """Find the delivery record tying this customer to this piece.
    Returns (True, delivery_log_id_or_None) or (False, None).

    Proof sources, in order: the asset ledger (asset_activity
    'delivered' rows — the send choke point's own record), the
    per-subscriber issue book (either of its two shapes in the
    tree), and the vault (a stored vault copy IS a delivery)."""
    email = (email or '').strip()
    if asset_id:
        try:
            import asset_registry as ar
            ar.ensure_tables(conn)
            row = conn.execute(
                "SELECT delivery_log_id FROM asset_activity WHERE"
                " asset_id = ? AND subscriber = ? AND action = 'delivered'"
                " ORDER BY id LIMIT 1", (asset_id, email)).fetchone()
            if row:
                return True, row[0]
        except sqlite3.Error:
            pass
    if article_id:
        cols = _table_cols(conn, 'subscriber_issues')
        if {'email', 'article_id'} <= cols:
            row = conn.execute(
                "SELECT id FROM subscriber_issues WHERE email = ?"
                " AND article_id = ? LIMIT 1",
                (email, int(article_id))).fetchone()
            if row:
                return True, row[0]
        if {'subscriber_email', 'reservoir_id'} <= _table_cols(
                conn, 'user_vault'):
            row = conn.execute(
                "SELECT id FROM user_vault WHERE subscriber_email = ?"
                " AND reservoir_id = ? LIMIT 1",
                (email, int(article_id))).fetchone()
            if row:
                return True, row[0]
    return False, None


# ---------------------------------------------------------------------
# Recording a grade
# ---------------------------------------------------------------------

def _subscriber_by_email(conn, email):
    if not email:
        return None
    row = conn.execute(
        "SELECT id, customer_no FROM subscribers WHERE email = ?",
        (email.strip().lower(),)).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT id, customer_no FROM subscribers WHERE email = ?",
            (email.strip(),)).fetchone()
    return row


def _piece_features(conn, article_id):
    """Word + photo counts of the piece as authored (reservoir copy),
    stored on the grade so the profile can reason about length and
    imagery even after the reservoir row is reused or purged."""
    if not article_id:
        return None, None
    try:
        row = conn.execute(
            "SELECT finished_newsletter FROM content_reservoir"
            " WHERE id = ?", (int(article_id),)).fetchone()
    except sqlite3.Error:
        return None, None
    if not row or not row[0]:
        return None, None
    html = row[0]
    photos = len(re.findall(r'<img\b', html, flags=re.IGNORECASE))
    text = re.sub(r'<[^>]+>', ' ', html)
    words = len(text.split())
    return words, photos


def _validate(stars, liked, tags):
    if stars is not None:
        stars = int(stars)
        if not 1 <= stars <= 5:
            raise ValueError('stars must be 1..5')
    if liked is not None:
        liked = 1 if liked in (1, True, '1', 'true', 'yes') else 0
    clean_tags = []
    for t in (tags or []):
        t = str(t).strip()
        if t not in TAGS:
            raise ValueError(f'unknown tag: {t}')
        if t not in clean_tags:
            clean_tags.append(t)
    return stars, liked, clean_tags


def _find_grade(conn, subscriber_id, email, asset_id, article_id):
    cur = conn.cursor()
    if asset_id and subscriber_id is not None:
        row = cur.execute(
            "SELECT id FROM issue_grades WHERE subscriber_id = ?"
            " AND asset_id = ?", (subscriber_id, asset_id)).fetchone()
        if row:
            return row[0]
    if article_id and subscriber_id is not None:
        row = cur.execute(
            "SELECT id FROM issue_grades WHERE subscriber_id = ?"
            " AND article_id = ?", (subscriber_id, article_id)).fetchone()
        if row:
            return row[0]
    if article_id and email:
        row = cur.execute(
            "SELECT id FROM issue_grades WHERE email = ?"
            " AND article_id = ?", (email, article_id)).fetchone()
        if row:
            return row[0]
    return None


def record_grade(conn, subscriber_id=None, email=None, asset_id=None,
                 article_id=None, liked=None, stars=None, comment=None,
                 tags=None, source='email_link', at=None,
                 require_delivery=True):
    """Record (or update) one customer's grade of one issue.

    One grade per customer per issue: a re-grade updates the same
    row — fields the caller provides overwrite, fields left None
    are kept. With require_delivery (the token paths), the grade
    is refused unless the delivery record ties this customer to
    this piece. The comment is card-guarded before storage."""
    ensure_tables(conn)
    crm.ensure_tables(conn)
    stars, liked, tags = _validate(stars, liked, tags)
    if stars is None and liked is None and not tags and not comment:
        raise ValueError('nothing to record: give stars, liked, '
                         'tags, or a comment')

    sub = None
    if subscriber_id is not None:
        row = conn.execute(
            "SELECT id, email, customer_no FROM subscribers"
            " WHERE id = ?", (subscriber_id,)).fetchone()
        if row:
            sub = row
            email = email or row[1]
    if sub is None and email:
        row = _subscriber_by_email(conn, email)
        if row:
            sub = (row[0], email, row[1])
            subscriber_id = row[0]
    customer_no = None
    if subscriber_id is not None:
        customer_no = crm.assign_customer_no(conn, subscriber_id)
    email = (email or '').strip() or None

    delivery_log_id = None
    if require_delivery:
        ok, delivery_log_id = delivery_proof(
            conn, email, asset_id=asset_id, article_id=article_id)
        if not ok:
            raise ValueError(
                'no delivery record ties this customer to this piece')

    issue_no = None
    if asset_id:
        issue = crm.register_piece_issue(conn, asset_id)
        issue_no = issue['issue_no']
    words, photos = _piece_features(conn, article_id)

    if comment:
        _, comment = crm.scan_for_card_data(str(comment).strip())
        comment = comment or None

    now = crm._now_iso(at)
    existing_id = _find_grade(conn, subscriber_id, email, asset_id,
                              article_id)
    cur = conn.cursor()
    if existing_id:
        row = cur.execute(
            "SELECT liked, stars, comment, tags FROM issue_grades"
            " WHERE id = ?", (existing_id,)).fetchone()
        merged_liked = liked if liked is not None else row[0]
        merged_stars = stars if stars is not None else row[1]
        merged_comment = comment if comment is not None else row[2]
        old_tags = json.loads(row[3]) if row[3] else []
        merged_tags = tags if tags else old_tags
        cur.execute(
            "UPDATE issue_grades SET liked = ?, stars = ?,"
            " comment = ?, tags = ?, updated_at = ? WHERE id = ?",
            (merged_liked, merged_stars, merged_comment,
             json.dumps(merged_tags), now, existing_id))
        conn.commit()
        grade_id = existing_id
        created = False
    else:
        cur.execute(
            "INSERT INTO issue_grades (subscriber_id, customer_no,"
            " email, asset_id, article_id, issue_no, delivery_log_id,"
            " liked, stars, comment, tags, source, piece_words,"
            " piece_photos, created_at, updated_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (subscriber_id, customer_no, email, asset_id, article_id,
             issue_no, delivery_log_id, liked, stars, comment,
             json.dumps(tags), source, words, photos, now, now))
        conn.commit()
        grade_id = cur.lastrowid
        created = True

    profile = None
    if subscriber_id is not None:
        profile = compute_profile(conn, subscriber_id)
        crm.record_event(
            conn, subscriber_id, 'issue_graded',
            ref=(crm.format_issue_no(issue_no) if issue_no
                 else f'article-{article_id}'),
            note=(f"{stars} star(s)" if stars else 'graded')
                 + (' · ' + ', '.join(tags) if tags else ''))
    return {'id': grade_id, 'created': created,
            'subscriber_id': subscriber_id, 'customer_no': customer_no,
            'issue_no': (crm.format_issue_no(issue_no)
                         if issue_no else None),
            'profile': profile}


def get_grade(conn, subscriber_id=None, email=None, asset_id=None,
              article_id=None):
    """The customer's current grade of one piece, or None."""
    ensure_tables(conn)
    gid = _find_grade(conn, subscriber_id, email, asset_id, article_id)
    if not gid:
        return None
    cur = conn.execute(
        "SELECT id, subscriber_id, customer_no, email, asset_id,"
        " article_id, issue_no, delivery_log_id, liked, stars,"
        " comment, tags, source, created_at, updated_at"
        " FROM issue_grades WHERE id = ?",
        (gid,))
    cols = [d[0] for d in cur.description]
    out = dict(zip(cols, cur.fetchone()))
    out['tags'] = json.loads(out['tags']) if out['tags'] else []
    return out


# ---------------------------------------------------------------------
# The preference profile — the point of the whole system
# ---------------------------------------------------------------------

def _comment_themes(comments):
    counts = {k: 0 for k in _THEME_KEYWORDS}
    for text in comments:
        low = (text or '').lower()
        for theme, words in _THEME_KEYWORDS.items():
            if any(w in low for w in words):
                counts[theme] += 1
    return {k: v for k, v in counts.items() if v}


def compute_profile(conn, subscriber_id, persist=True):
    """Recompute the customer's rolling preference profile from ALL
    his grades and (by default) store it on the retention record.

    The profile is deliberately explainable — every field traces to
    counts of things the customer himself said or tapped:
      photo_affinity   (photo_liked - photo_disliked) / photo taps,
                       in [-1, 1]; 0 when he never tapped a photo tag
      target_photo_count  1 when photo_disliked >= 2 and dominates
                       (his "you always put a photo and I don't like
                       it"), 3 when photo_liked >= 2 and dominates,
                       else 2 (inside James's 2-3 band by default)
      length_band      'short' when too_long >= 2 and dominates,
                       'long' when too_short >= 2 and dominates,
                       else 'standard'
      style signals    style_liked / style_disliked ride tag_counts
    A change of band or photo target is written to the retention
    timeline as a 'preference_shift' event — the moment the house
    learned something is itself part of the customer's history."""
    ensure_tables(conn)
    crm.ensure_tables(conn)
    rows = conn.execute(
        "SELECT stars, liked, comment, tags FROM issue_grades"
        " WHERE subscriber_id = ? ORDER BY id", (subscriber_id,)).fetchall()
    tag_counts = {}
    comments = []
    star_vals = []
    like_vals = []
    for stars, liked, comment, tags_json in rows:
        if stars is not None:
            star_vals.append(stars)
        if liked is not None:
            like_vals.append(liked)
        if comment:
            comments.append(comment)
        for t in (json.loads(tags_json) if tags_json else []):
            tag_counts[t] = tag_counts.get(t, 0) + 1

    photo_liked = tag_counts.get('photo_liked', 0)
    photo_disliked = tag_counts.get('photo_disliked', 0)
    photo_taps = photo_liked + photo_disliked
    photo_affinity = ((photo_liked - photo_disliked) / photo_taps
                      if photo_taps else 0.0)
    if photo_disliked >= 2 and photo_disliked > photo_liked:
        target_photos = 1
    elif photo_liked >= 2 and photo_liked > photo_disliked:
        target_photos = 3
    else:
        target_photos = 2

    too_long = tag_counts.get('too_long', 0)
    too_short = tag_counts.get('too_short', 0)
    if too_long >= 2 and too_long > too_short:
        length_band = 'short'
    elif too_short >= 2 and too_short > too_long:
        length_band = 'long'
    else:
        length_band = 'standard'

    profile = {
        'subscriber_id': subscriber_id,
        'grades_count': len(rows),
        'avg_stars': (round(sum(star_vals) / len(star_vals), 2)
                      if star_vals else None),
        'like_ratio': (round(sum(like_vals) / len(like_vals), 2)
                       if like_vals else None),
        'photo_affinity': round(photo_affinity, 2),
        'length_band': length_band,
        'target_photo_count': target_photos,
        'tag_counts': tag_counts,
        'comment_themes': _comment_themes(comments),
        'recent_comments': comments[-3:],
    }
    if persist and rows:
        customer_no = crm.assign_customer_no(conn, subscriber_id)
        old = conn.execute(
            "SELECT length_band, target_photo_count FROM"
            " customer_preferences WHERE subscriber_id = ?",
            (subscriber_id,)).fetchone()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO customer_preferences (subscriber_id,"
            " customer_no, grades_count, avg_stars, like_ratio,"
            " photo_affinity, length_band, target_photo_count,"
            " tag_counts, comment_themes, updated_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(subscriber_id) DO UPDATE SET"
            " customer_no = excluded.customer_no,"
            " grades_count = excluded.grades_count,"
            " avg_stars = excluded.avg_stars,"
            " like_ratio = excluded.like_ratio,"
            " photo_affinity = excluded.photo_affinity,"
            " length_band = excluded.length_band,"
            " target_photo_count = excluded.target_photo_count,"
            " tag_counts = excluded.tag_counts,"
            " comment_themes = excluded.comment_themes,"
            " updated_at = excluded.updated_at",
            (subscriber_id, customer_no, profile['grades_count'],
             profile['avg_stars'], profile['like_ratio'],
             profile['photo_affinity'], length_band, target_photos,
             json.dumps(tag_counts), json.dumps(profile['comment_themes']),
             crm._now_iso()))
        conn.commit()
        profile['customer_no'] = customer_no
        if old and (old[0] != length_band or old[1] != target_photos):
            crm.record_event(
                conn, subscriber_id, 'preference_shift',
                note=f"length {old[0]} -> {length_band}; "
                     f"photos {old[1]} -> {target_photos} "
                     f"(from {len(rows)} graded issues)")
    return profile


def stored_profile(conn, subscriber_id):
    """The profile as stored on the retention record (no recompute),
    in the same shape compute_profile returns. None if the customer
    has never graded."""
    ensure_tables(conn)
    row = conn.execute(
        "SELECT customer_no, grades_count, avg_stars, like_ratio,"
        " photo_affinity, length_band, target_photo_count, tag_counts,"
        " comment_themes, updated_at FROM customer_preferences"
        " WHERE subscriber_id = ?", (subscriber_id,)).fetchone()
    if not row:
        return None
    return {'subscriber_id': subscriber_id, 'customer_no': row[0],
            'grades_count': row[1], 'avg_stars': row[2],
            'like_ratio': row[3], 'photo_affinity': row[4],
            'length_band': row[5], 'target_photo_count': row[6],
            'tag_counts': json.loads(row[7]) if row[7] else {},
            'comment_themes': json.loads(row[8]) if row[8] else {},
            'updated_at': row[9]}


def serve_adjustments(conn, subscriber_id):
    """THE SERVE-SIDE READ HOOK: what the beat / curation reads
    before composing this customer's next issue. Defaults are
    James's house shape (2 photos, standard length) for a customer
    with no grading history; a graded customer's profile speaks
    instead. Photo count + length band are the mechanical legs —
    the per-recipient render path passes them straight into the
    newsletter engine."""
    profile = stored_profile(conn, subscriber_id)
    if not profile or not profile['grades_count']:
        return {'photo_count': 2, 'length_band': 'standard',
                'photo_affinity': 0.0, 'based_on': 0}
    return {'photo_count': profile['target_photo_count'],
            'length_band': profile['length_band'],
            'photo_affinity': profile['photo_affinity'],
            'based_on': profile['grades_count']}


# ---------------------------------------------------------------------
# The rating block — a MOVABLE component (placement is a testing
# question, James's ruling; 'bottom' is the starting candidate)
# ---------------------------------------------------------------------

def render_rating_block(base_url, token, placement='bottom'):
    """Email-safe HTML for the grade block. Email holds no forms:
    the star / liked links carry the delivery token to the grading
    page (a one-tap star or like records on landing); the comment
    and tags are written on that page. The block is a pure function
    of (base_url, token) so the send choke point can inject it at
    whatever placement the current test is running."""
    base = (base_url or '').rstrip('/')
    t = token
    star_links = ' '.join(
        f"<a href='{base}/grade?t={t}&stars={n}' title='{n} star(s)'"
        f" style='color:#d4a853; text-decoration:none; font-size:22px;"
        f" padding:0 3px;'>&#9733;</a>" for n in range(1, 6))
    return (
        "<div class='silvius-grade-block' "
        f"data-placement='{placement}' "
        "style='margin:28px 0 8px; padding:18px 16px; "
        "border-top:2px solid #d4a853; border-bottom:1px solid #1e293b; "
        "text-align:center; font-family:Georgia,serif;'>"
        "<div style='font-size:13px; letter-spacing:2px; "
        "text-transform:uppercase; color:#d4a853; margin-bottom:6px;'>"
        "Grade This Letter</div>"
        "<div style='font-size:13px; color:#94a3b8; margin-bottom:10px;'>"
        "Your grade tunes your next issues — the writing, the photos, "
        "the length.</div>"
        f"<div style='margin-bottom:10px;'>{star_links}</div>"
        "<div style='font-size:14px;'>"
        f"<a href='{base}/grade?t={t}&liked=1' style='color:#34d399; "
        "text-decoration:none; margin-right:18px;'>&#128077; I liked it</a>"
        f"<a href='{base}/grade?t={t}&liked=0' style='color:#f87171; "
        "text-decoration:none;'>&#128078; Not for me</a>"
        "</div>"
        "<div style='margin-top:10px; font-size:13px;'>"
        f"<a href='{base}/grade?t={t}' style='color:#93c5fd;'>"
        "Add a comment — tell us what fit and what didn't</a>"
        "</div></div>")


def inject_rating_block(html, block, placement='bottom'):
    """Place the block in a rendered piece. 'bottom' (the starting
    candidate) goes before </body> when the piece has one, else at
    the end; 'top' goes right after the hero image — the two arms
    of the placement test James ordered. Unknown placements fall
    back to bottom."""
    if not html or not block or 'silvius-grade-block' in html:
        return html
    if placement == 'top':
        m = re.search(r'<img\b[^>]*>', html, flags=re.IGNORECASE)
        if m:
            # after the hero's caption div when one follows the img
            tail = html[m.end():]
            close = tail.find('</div>')
            at = m.end() + (close + len('</div>') if close != -1
                            and close < 600 else 0)
            return html[:at] + block + html[at:]
    idx = html.lower().rfind('</body>')
    if idx != -1:
        return html[:idx] + block + html[idx:]
    return html + block


# ---------------------------------------------------------------------
# The grading page (server-rendered; the comment is written here)
# ---------------------------------------------------------------------

def render_grade_page(base_url, token, payload, current=None,
                      notice=None):
    """The small grading page a token link lands on. Self-contained
    (no external assets), styled to the piece. The form posts back
    to /api/grade-form; the star/like one-taps arrive as query
    params and are already recorded by the route before this page
    renders — the page says so."""
    import html as _html
    base = (base_url or '').rstrip('/')
    current = current or {}
    cur_stars = current.get('stars')
    cur_liked = current.get('liked')
    cur_tags = set(current.get('tags') or [])
    cur_comment = current.get('comment') or ''
    ref = ''
    if payload.get('ar'):
        ref = f"Article {payload['ar']}"
    elif payload.get('as'):
        ref = f"Asset {payload['as']}"

    def star_row():
        out = []
        for n in range(1, 6):
            filled = cur_stars and n <= cur_stars
            out.append(
                f"<a href='{base}/grade?t={token}&stars={n}' "
                f"style='color:{'#d4a853' if filled else '#475569'}; "
                "text-decoration:none; font-size:30px; padding:0 4px;'>"
                "&#9733;</a>")
        return ''.join(out)

    tag_boxes = ''.join(
        f"<label style='display:inline-block; margin:4px; padding:7px 11px; "
        f"border:1px solid {'#d4a853' if key in cur_tags else '#334155'}; "
        f"border-radius:14px; font-size:13px; color:#e2e8f0; cursor:pointer;'>"
        f"<input type='checkbox' name='tags' value='{key}' "
        f"{'checked' if key in cur_tags else ''}> {label}</label>"
        for key, label in TAGS.items())
    liked_note = ''
    if cur_liked is not None:
        liked_note = ('You marked this one: <strong>'
                      + ('liked it' if cur_liked else 'not for me')
                      + '</strong>. ')
    notice_html = (
        f"<p style='color:#34d399;'>{_html.escape(notice)}</p>"
        if notice else '')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Grade This Letter — Silvius</title></head>
<body style="margin:0; background:#0b0f19; color:#e6e8f0;
 font-family:Georgia,serif;">
<div style="max-width:560px; margin:0 auto; padding:36px 22px;">
<div style="font-size:11px; letter-spacing:3px; text-transform:uppercase;
 color:#d4a853;">The Silvius Empire &bull; Intelligence Service</div>
<h1 style="font-weight:normal; color:#f1f5f9;">Grade This Letter</h1>
<p style="color:#94a3b8;">{ref} &mdash; your grade is the truth we steer
by: it tunes the writing, the photos, and the length of your next
issues.</p>
{notice_html}
<div style="text-align:center; margin:18px 0;">{star_row()}</div>
<p style="text-align:center;">
<a href="{base}/grade?t={token}&liked=1" style="color:#34d399;
 text-decoration:none; margin-right:18px;">&#128077; I liked it</a>
<a href="{base}/grade?t={token}&liked=0" style="color:#f87171;
 text-decoration:none;">&#128078; Not for me</a></p>
<p style="color:#94a3b8; font-size:14px;">{liked_note}Tap any that fit,
and tell us in your own words:</p>
<form method="post" action="{base}/api/grade-form">
<input type="hidden" name="t" value="{token}">
<div>{tag_boxes}</div>
<textarea name="comment" rows="5" placeholder="What fit? What didn't?
Too technical, too long, the photo, the style — your words steer the
next issue." style="width:100%; margin-top:14px; padding:10px;
 background:#0f172a; color:#e6e8f0; border:1px solid #334155;
 border-radius:6px; font-family:Georgia,serif; font-size:14px;"
>{_html.escape(cur_comment)}</textarea>
<button type="submit" style="margin-top:14px; width:100%;
 background:#d97706; color:#fff; padding:13px; border:0;
 border-radius:6px; font-weight:bold; letter-spacing:1px;
 text-transform:uppercase; font-size:13px; cursor:pointer;"
>Save My Grade</button>
</form>
<p style="color:#475569; font-size:12px; margin-top:16px;">One grade
per issue — saving again updates the same grade, never a second
one.</p>
</div></body></html>"""


# ---------------------------------------------------------------------
# Legacy fold-in — issue_ratings is superseded, its stars are not lost
# ---------------------------------------------------------------------

def migrate_legacy_ratings(conn):
    """Fold legacy issue_ratings rows (email, article_id, rating)
    into issue_grades as stars-only grades (source 'legacy').
    One-way and idempotent: a legacy row already folded is skipped.
    Returns how many rows were folded."""
    ensure_tables(conn)
    if not _table_cols(conn, 'issue_ratings'):
        return 0
    folded = 0
    rows = conn.execute(
        "SELECT email, article_id, rating FROM issue_ratings").fetchall()
    for email, article_id, rating in rows:
        if not email or not article_id or not rating:
            continue
        try:
            record_grade(conn, email=email, article_id=article_id,
                         stars=int(rating), source='legacy',
                         require_delivery=False)
            folded += 1
        except ValueError:
            continue
    return folded


def list_recent_grades(conn, limit=100):
    """House read: the newest grades across customers (admin side)."""
    ensure_tables(conn)
    cur = conn.execute(
        "SELECT id, customer_no, email, asset_id, article_id,"
        " issue_no, liked, stars, comment, tags, source, updated_at"
        " FROM issue_grades ORDER BY updated_at DESC, id DESC"
        " LIMIT ?", (limit,))
    cols = [d[0] for d in cur.description]
    out = []
    for r in cur.fetchall():
        d = dict(zip(cols, r))
        d['tags'] = json.loads(d['tags']) if d['tags'] else []
        out.append(d)
    return out
