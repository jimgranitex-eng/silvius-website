#!/usr/bin/env python3
"""Reservoir policy — CC-6 age-gating + CC-7 invented-class control.

Fix-it-all Desk C, 2026-12-10. Single home for the rules the beat
copies (app.py, scheduler.py, celery_app.py) share when they claim a
banked piece from content_reservoir:

CC-6 — news is claimed NEWEST-FIRST, and news rows older than
NEWS_AGE_DAYS are not served at all (they stay banked, marked by
their age — nothing is deleted). Evergreen classes may stay banked:
a row whose source class is evergreen is exempt from the age cap.

CC-7 — the invented classes named by the Code=Content audit are
recognised from the piece itself (and its raw_source_data marker),
stamped into the asset registry record at claim/send time via
asset_registry.gate_for_send(source_kind=...), and EXCLUDED from
paid-tier issues. For free/trial tiers they are labelled, not
silently served: the registry record carries the invented
source_kind, and label_for_piece() gives the on-piece label text.

Invented classes (audit §C):
  invented-fallback   v2_engine generic "telemetry / paradigm shifts /
                      field operatives" paragraphs
  invented-refill     refill_tank.py templated evergreen briefings
  invented-stockpile  populate_stockpile.py AI "Timeless Tidbits"
  invented-fixed-insert  the fixed "Espresso-Rubbed Winter Ribeye"
                      block stamped into every culinary dossier
                      (retired in v2_engine 2026-12-10; detection kept
                      so banked copies carrying it are still caught)

No app imports — stdlib only, safe for every beat copy and for tests.
"""
import re
from datetime import datetime, timezone, timedelta

# House parameter (labelled as such): a banked NEWS row older than
# this many days is stale-at-serve and is not claimed. James's spec
# is "real-time information"; 7 days is the desk's conservative cap
# until he names his own number.
NEWS_AGE_DAYS = 7

# Door topic -> reservoir shelf names (Fix 3A, 2026-12-11). The
# signup doors and the scheduler speak the eleven canonical sector
# names (scheduler._CANONICAL_TOPICS); the banked reservoir stock —
# the maze cells the refill builds actually write — lives under the
# shelf names the stock builds use. The two vocabularies disagree
# for four sectors, and the disagreement is not cosmetic: a "Food"
# signup claimed only niche_topic='Food', so the Spanish Food stock
# banked under "Culinary Arts & Recipes" was unreachable and the
# customer got the at-signup English generation instead (the live
# ES re-walk of 2026-12-11 02:12 ET). A claim for a door topic now
# reads its shelf as well. Only evidenced equivalences are mapped —
# the culinary shelf is the stock build's own recipe/cooking shelf
# (ws5 stock builds), Market Intelligence is the money shelf,
# Founder Growth Playbooks the business/productivity shelf. Sectors
# with no shelf (Lifestyle, Fashion, Travel, Health, Tech) claim
# their exact name only; for a non-English customer that means the
# honest no-stock outcome until stock exists under some name.
TOPIC_ALIASES = {
    'food': ('Culinary Arts & Recipes',),
    'kitchen': ('Culinary Arts & Recipes',),
    'finance': ('Market Intelligence',),
    'productivity': ('Founder Growth Playbooks',),
}


def topic_aliases(topic):
    """Every reservoir topic name a claim for `topic` may draw
    from: the topic itself first (exact-name stock always wins its
    place in the newest-first order), then its mapped shelf names.
    A topic that IS a shelf name claims itself only."""
    t = str(topic or '').strip()
    out = [t] if t else []
    for alias in TOPIC_ALIASES.get(t.lower(), ()):
        if alias not in out:
            out.append(alias)
    return out

INVENTED_FALLBACK = "invented-fallback"
INVENTED_REFILL = "invented-refill"
INVENTED_STOCKPILE = "invented-stockpile"
INVENTED_FIXED_INSERT = "invented-fixed-insert"

INVENTED_KINDS = frozenset({
    INVENTED_FALLBACK, INVENTED_REFILL, INVENTED_STOCKPILE,
    INVENTED_FIXED_INSERT,
})
# Classes that may stay banked indefinitely (exempt from the age cap).
# Invented evergreen is still invented for paid-tier purposes.
EVERGREEN_KINDS = frozenset({"evergreen", INVENTED_REFILL, INVENTED_STOCKPILE})

_FALLBACK_MARKERS = (
    "initial telemetry suggests",
    "field operatives are closely monitoring key vectors",
    "further localized data collection is required to solidify",
    "operators are advised to maintain a holding pattern until secondary metrics",
)
_REFILL_MARKERS = (
    "source=refill_tank",
    "- practical briefing</h2>",
    "start with one change you can apply this week.",
    "a simple routine beats a complicated plan every time.",
    "small, repeatable actions produce the best long-term outcomes.",
    "pick one measurable goal, execute for seven days",
)
_STOCKPILE_MARKERS = (
    "timeless tidbits",
    "source=populate_stockpile",
    "timeless_stockpile",
)
FIXED_INSERT_MARKER = "espresso-rubbed winter ribeye"

ON_PIECE_LABELS = {
    INVENTED_FALLBACK: "House evergreen briefing — not live reporting.",
    INVENTED_REFILL: "House evergreen briefing — not live reporting.",
    INVENTED_STOCKPILE: "Timeless feature — house archive, not live reporting.",
    INVENTED_FIXED_INSERT: "House recipe feature — standing insert.",
}


def contains_fixed_insert(html):
    return FIXED_INSERT_MARKER in (html or "").lower()


def classify_piece(html, raw_source_data=None):
    """Return the source_kind for a banked/generated piece.

    Detection order matters: the fixed insert can ride inside an
    otherwise live-sourced dossier, so it is reported as an
    additional flag via contains_fixed_insert(); the piece's primary
    class below is the first invented class that constitutes the
    piece itself. Default is the house's ordinary class.
    """
    text = (html or "").lower()
    raw = (raw_source_data or "").lower()
    _m = re.search(r"silvius-source-kind:\s*([a-z0-9\-]+)", text)
    if _m and _m.group(1) in INVENTED_KINDS:
        return _m.group(1)
    if any(m in raw or m in text for m in _STOCKPILE_MARKERS):
        return INVENTED_STOCKPILE
    if "source=refill_tank" in raw or (
            "- practical briefing</h2>" in text
            and any(m in text for m in _REFILL_MARKERS[2:])):
        return INVENTED_REFILL
    if any(m in text for m in _FALLBACK_MARKERS):
        return INVENTED_FALLBACK
    return "house-synthesis"


def is_invented(source_kind):
    return source_kind in INVENTED_KINDS


def is_evergreen(source_kind):
    return source_kind in EVERGREEN_KINDS


def label_for_piece(source_kind, html=None):
    """On-piece label for an invented class, or None for live classes."""
    if html and contains_fixed_insert(html) and not is_invented(source_kind):
        return ON_PIECE_LABELS[INVENTED_FIXED_INSERT]
    return ON_PIECE_LABELS.get(source_kind)


def piece_is_invented(html, raw_source_data=None):
    """True when the piece IS an invented class or CARRIES the fixed
    insert (a paid issue must contain neither)."""
    if contains_fixed_insert(html):
        return True
    return is_invented(classify_piece(html, raw_source_data))


def paid_tier_for_plan(plan):
    """Paid tier = a plan that is not trial/free. Unknown/empty plans
    are treated as NOT paid (the beat's historical default was trial),
    but a named paid plan (standard/premium/pro/starter-paid) is."""
    p = str(plan or "").strip().lower()
    if not p or p in ("trial", "free", "free trial"):
        return False
    return True


def parse_created_at(value):
    if not value:
        return None
    s = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except Exception:
        try:
            dt = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def row_age_days(created_at, now=None):
    dt = parse_created_at(created_at)
    if dt is None:
        return None
    return ((now or datetime.now(timezone.utc)) - dt).total_seconds() / 86400.0


def row_is_claimable(row, paid_tier=False, now=None, news_age_days=NEWS_AGE_DAYS):
    """The CC-6/CC-7 claim filter for one reservoir row (dict-like
    with finished_newsletter / raw_source_data / created_at)."""
    html = row.get("finished_newsletter") if hasattr(row, "get") else None
    raw = row.get("raw_source_data") if hasattr(row, "get") else None
    kind = classify_piece(html, raw)
    if paid_tier and piece_is_invented(html, raw):
        return False
    if not is_evergreen(kind):
        age = row_age_days(row.get("created_at") if hasattr(row, "get") else None, now)
        # An unparseable/absent date cannot prove freshness — fail
        # closed for news classes (evergreen exempt above).
        if age is None or age > news_age_days:
            return False
    return True


def claim_one(fetch_all_fn, topic, paid_tier=False, now=None,
              news_age_days=NEWS_AGE_DAYS, candidate_limit=200,
              language=None, rights_ok_fn=None):
    """Claim selection shared by the beat copies.

    fetch_all_fn(sql, params) must return dict-like rows. Candidates
    are read NEWEST-FIRST (ORDER BY id DESC — CC-6 reverses the old
    oldest-first claim); the first row passing row_is_claimable is
    returned, or None when no claimable stock exists (the caller then
    seeds/skips — it must NOT fall back to stale or, for paid tiers,
    invented stock).

    topic (Fix 3A, 2026-12-11): the claim reads the topic's whole
    shelf — the topic name itself plus the reservoir shelf names
    topic_aliases() maps it to — merged newest-first. The doors'
    sector names and the reservoir's banked names are two
    vocabularies for the same shelves; the claim is where they meet.

    language (Customer-Journey Fix Wave, 2026-12-10): when given,
    candidates are restricted to the customer's maze language
    (COALESCE(language,'en') — rows banked before the column existed
    are English). None claimable in-language returns None; the
    CALLER decides whether an any-language claim is acceptable and
    must log it when it serves one — a silent language fallback is
    the defect the outside test named. On a book whose reservoir has
    no language column at all, the filter degrades to the plain
    topic claim (the column's absence is a schema state, not a
    customer state).

    rights_ok_fn (Fix 2, 2026-12-11): an optional predicate
    row -> bool mirroring the asset gate's legal policy for images
    (True when every photograph the piece carries — its body <img>s
    plus hero_image_url — is on the rights record). When supplied,
    claimable rows are considered in the same newest-first order
    but a rights-covered row is PREFERRED: the first covered row
    wins over a newer uncovered one. When NO claimable row is
    covered, the first claimable row is returned exactly as before —
    the send then meets the gate, which refuses it honestly; the
    preference never manufactures a pass, it only avoids a refusal
    that a covered sibling piece makes unnecessary. The predicate
    is the caller's to build (it needs the caller's DB); a predicate
    that raises is treated as "not covered" for that row, never as
    a claim failure. Default None = the historic behaviour, so the
    beat copies that pass no predicate are untouched.
    """
    # Column ladder: fullest first (hero_image_url feeds the rights
    # predicate), degrading exactly as the historic queries did —
    # a book missing a column loses that column, not the claim, and
    # the language filter is retried at every rung before it is
    # given up (its absence is a schema state, not a customer state).
    _col_sets = (
        "id, finished_newsletter, raw_source_data, created_at, hero_image_url",
        "id, finished_newsletter, raw_source_data, created_at",
        "id, finished_newsletter, created_at",
    )
    # Fix 3A: candidates are read per topic name — the door topic
    # plus its shelf aliases (topic_aliases) — with the HISTORIC
    # per-query shape unchanged (topic, [language,] limit), then
    # merged, deduped by id, and re-ordered newest-first across the
    # whole set, capped at candidate_limit exactly as the single
    # historic read was. A rung of the ladder is abandoned only
    # when every topic's read on it raises (a missing column is a
    # property of the table, not of one topic).
    def _read_candidates(with_language):
        for _cols in _col_sets:
            merged = {}
            failed = False
            for _topic in topic_aliases(topic):
                try:
                    if with_language:
                        part = fetch_all_fn(
                            "SELECT " + _cols + " FROM content_reservoir "
                            "WHERE niche_topic = ? AND is_used = 0 "
                            "AND COALESCE(language, 'en') = ? "
                            "ORDER BY id DESC LIMIT ?",
                            (_topic, language, candidate_limit))
                    else:
                        part = fetch_all_fn(
                            "SELECT " + _cols + " FROM content_reservoir "
                            "WHERE niche_topic = ? AND is_used = 0 "
                            "ORDER BY id DESC LIMIT ?",
                            (_topic, candidate_limit))
                except Exception:
                    failed = True
                    break
                for _r in (part or []):
                    _d = dict(_r)
                    _rid = _d.get('id')
                    if _rid is not None and _rid not in merged:
                        merged[_rid] = _d
                    elif _rid is None:
                        merged[id(_d)] = _d
            if failed:
                continue
            out = sorted(
                merged.values(),
                key=lambda r: (r.get('id') is None, -(r.get('id') or 0)))
            return out[:candidate_limit]
        return None

    rows = None
    if language:
        rows = _read_candidates(True)
    if rows is None:
        rows = _read_candidates(False)
    if rows is None:
        rows = []
    claimable = [row for row in rows
                 if row_is_claimable(row, paid_tier=paid_tier, now=now,
                                     news_age_days=news_age_days)]
    if rights_ok_fn is not None:
        for row in claimable:
            try:
                if rights_ok_fn(row):
                    return row
            except Exception:
                continue
    return claimable[0] if claimable else None


def strip_fixed_insert(html):
    """Remove a banked fixed Ribeye insert block from a piece.

    The insert is one outer <div> containing exactly one nested
    <div> (the image frame). Returns the html without it; unchanged
    when absent. Used for manifested-stock rotation of banked
    culinary dossiers (the generator no longer emits the block)."""
    if not html or not contains_fixed_insert(html):
        return html
    low = html.lower()
    marker = low.find(FIXED_INSERT_MARKER)
    start = low.rfind("<div", 0, marker)
    if start < 0:
        return html
    # Walk div nesting from the insert's outer div to its close.
    depth, i = 0, start
    for m in re.finditer(r"<div\b|</div>", html[start:], flags=re.I):
        if m.group(0).lower().startswith("</"):
            depth -= 1
            if depth == 0:
                return html[:start] + html[start + m.end():]
        else:
            depth += 1
    return html
