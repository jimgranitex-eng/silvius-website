#!/usr/bin/env python3
"""T360-4 — Hero repetition fix at the serve layer (Fix Wave 3,
Leg 10, 2026-12-10).

MEASURED (THREE-SIXTY-CHECK §d / SUPPLIER-SCORECARD §4, re-measured
this run against the lab book): only 9 distinct first-image sources
head the whole stockpile; the Unsplash photo
photo-1451187580459-43490279c0fa heads 588 reservoir rows across 49
distinct texts. It is slotted TWICE in GLOBAL_IMAGE_MAP (DEF-1 in
'default', TECH-5 in 'tech' — same photo, two slot IDs) and is
agents/content_engine.py's hard-coded default hero. Random choice
over a 5-photo pool also means a subscriber's successive issues
repeat a hero by chance alone — nothing checked per customer.

THE FIX (serve layer, two legs):
  1. POOL HYGIENE — dedupe_pool() collapses a pool to distinct
     photographs (identity = the Unsplash photo id, else the URL
     without its query string, so DEF-1/TECH-5-style double slots
     count once). The renderers' topic pools pass through it.
  2. PER-SUBSCRIBER ROTATION — choose_hero() picks, for THIS
     subscriber, the pool photograph they have gone longest without
     seeing (never-seen first), based on their delivered history:
     asset_activity 'delivered' rows -> asset_registry.image_ref,
     plus the first <img> of each subscriber_issues row (the two
     records every proven send already writes — no new table).
     Deterministic (least-recently-seen, pool order as tiebreak):
     the same history always yields the same next hero, which is
     what makes it testable and auditable.

Wiring: app.py's trial-activation render (the per-recipient render
that previously passed hero_image_override=None and let the
renderer roll dice) now computes the override through
hero_for_subscriber() when the caller supplied none. Explicit
caller-supplied heroes are never overridden.
"""
import re

_IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.I)
_PHOTO_ID_RE = re.compile(r'(photo-[0-9a-zA-Z\-]+)')


def hero_identity(ref):
    """The photograph's identity, independent of slot/query dressing:
    the Unsplash photo id when present, else the URL sans query,
    else the raw ref."""
    if not ref:
        return None
    m = _PHOTO_ID_RE.search(str(ref))
    if m:
        return m.group(1)
    return str(ref).split('?')[0].strip()


def dedupe_pool(pool):
    """Distinct photographs only, first occurrence wins, order kept."""
    seen, out = set(), []
    for url in pool or []:
        ident = hero_identity(url)
        if ident and ident not in seen:
            seen.add(ident)
            out.append(url)
    return out


def recent_hero_identities(conn, email=None, subscriber_id=None,
                           limit=50):
    """This subscriber's served hero identities, most recent first,
    from the records a proven send already writes. Missing tables /
    columns degrade to an empty history (rotation then behaves as
    first-serve), never an exception."""
    idents = []

    def _add(ref):
        ident = hero_identity(ref)
        if ident and ident not in idents:
            idents.append(ident)

    try:
        if email:
            rows = conn.execute(
                "SELECT a.image_ref FROM asset_activity act"
                " JOIN asset_registry a ON a.asset_id = act.asset_id"
                " WHERE act.action = 'delivered'"
                " AND act.counterparty = ?"
                " ORDER BY act.id DESC LIMIT ?",
                (email, limit)).fetchall()
            for r in rows:
                _add(r[0] if not isinstance(r, dict) else r.get('image_ref'))
    except Exception:
        pass
    try:
        q = ("SELECT content FROM subscriber_issues WHERE "
             + ("email = ?" if email else "subscriber_id = ?")
             + " ORDER BY id DESC LIMIT ?")
        key = email if email else subscriber_id
        if key is not None:
            rows = conn.execute(q, (key, limit)).fetchall()
            for r in rows:
                content = r[0] if not isinstance(r, dict) else r.get('content')
                m = _IMG_SRC_RE.search(content or '')
                if m:
                    _add(m.group(1))
    except Exception:
        pass
    return idents


def choose_hero(pool, recent_identities):
    """The pool photograph this subscriber has gone longest without:
    never-seen photographs first (pool order), otherwise the one
    whose last sighting is oldest. None for an empty pool."""
    pool = dedupe_pool(pool)
    if not pool:
        return None
    recent = list(recent_identities or [])
    for url in pool:
        if hero_identity(url) not in recent:
            return url
    # Every photograph seen: pick the least-recently seen.
    return max(pool, key=lambda u: recent.index(hero_identity(u)))


def _delivered_hero_identities_for_others(conn, email, limit=200):
    """Hero identities of letters DELIVERED to other recipients —
    the avoidance set for a first serve. Only proven deliveries
    count: a hero merely registered during a failed send is not
    avoided, so a legitimate retry of this recipient's own letter
    keeps its hero (and the duplicate-serve gate governs it, as
    designed). Missing tables degrade to an empty set."""
    idents = set()
    if not email:
        return idents
    try:
        rows = conn.execute(
            "SELECT a.image_ref FROM asset_activity act"
            " JOIN asset_registry a ON a.asset_id = act.asset_id"
            " WHERE act.action = 'delivered' AND act.subscriber != ?"
            " ORDER BY act.id DESC LIMIT ?",
            (email, limit)).fetchall()
        for r in rows:
            ref = r[0] if not isinstance(r, dict) else r.get('image_ref')
            ident = hero_identity(ref)
            if ident:
                idents.add(ident)
    except Exception:
        pass
    return idents


def hero_for_subscriber(conn, pool, email=None, subscriber_id=None):
    """Serve-layer entry point: rotation choice for one recipient."""
    recent = recent_hero_identities(conn, email=email,
                                    subscriber_id=subscriber_id)
    if not recent:
        # First serve (Customer-Journey Fix Wave, Finding 8,
        # lab-proven): pool order made EVERY new subscriber's first
        # letter head with pool[0]. Two different customers' first
        # letters on a topic then carried the same hero photograph,
        # and the likeness gate (asset_registry) judged the second
        # letter the same product as the first (image exact match)
        # and refused its send — a legitimate signup unserved. The
        # first-serve tiebreak is now rotated by a stable
        # per-recipient offset (same recipient, same start point —
        # deterministic and auditable, like the rest of this
        # module); once a recipient has history, their own
        # least-recently-seen order governs exactly as before.
        pool = dedupe_pool(pool)
        key = email or (str(subscriber_id)
                        if subscriber_id is not None else None)
        if pool and key:
            import hashlib
            off = int(hashlib.sha256(
                str(key).strip().lower().encode('utf-8')
            ).hexdigest()[:8], 16) % len(pool)
            if off:
                pool = pool[off:] + pool[:off]
            # Offsets can still collide on a small pool (two
            # recipients, one start point): a first serve also
            # avoids any hero already DELIVERED to another
            # customer when the pool offers an alternative — the
            # exact pair the likeness gate refuses. All-delivered
            # pools fall back to the rotated order unchanged.
            avoid = _delivered_hero_identities_for_others(
                conn, email)
            if avoid:
                for url in pool:
                    if hero_identity(url) not in avoid:
                        return url
    return choose_hero(pool, recent)
