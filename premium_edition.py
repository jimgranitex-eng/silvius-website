#!/usr/bin/env python3
"""Premium edition composition — the Premium tier's real product
(Premium Build-Out, 2026-12-10, James's 22:33 ET order: "you're
going to have to help me build it out and put it there").

Before this module, Premium ($19.99/mo) delivered exactly what
Standard ($9.99/mo) delivered — TIER-TRUTH F-3: same piece, same
cadence, same template; the tier cards differed only in name and
price, and Desk 2 of the Pass-Exchange Dossier graded that partial
exchange. Premium is now a defined product, every element of it
served by a system the house already runs:

  1. THE FULL SHELF — every Premium letter carries TWO briefings:
     the day's briefing on the subscriber's chosen sector, plus a
     second briefing from a rotating second sector. The rotation
     walks the canonical sector list the reservoir serves
     (scheduler._CANONICAL_TOPICS), one different sector per day,
     never the lead sector. Cashed by: content_reservoir +
     reservoir_policy.claim_one under the same CC-6/CC-7 paid rules
     as the lead claim (newest-first, news age cap, invented classes
     excluded for paid tiers).

  2. THE SUNDAY DEEP DIVE — on Sundays the Premium letter adds a
     third piece: the longest claimable full-length briefing in the
     subscriber's own sector (word count measured the way
     issue_grading counts piece features), at or above
     DEEP_DIVE_MIN_WORDS. If no piece in the sector clears the bar
     that week, no Deep Dive rides — a short piece is never padded
     up into one. Cashed by: the reservoir candidate scan +
     reservoir_policy.row_is_claimable.

  3. FIRST IN LINE — the delivery beats serve Premium subscribers
     first in every window, so Premium takes first pick of the
     day's freshest stock (claims run newest-first, CC-6) and its
     letters leave first. Cashed by: the beat target ordering in
     app.py / scheduler.py (`sort_targets` here).

  4. FRONT-OF-QUEUE SUPPORT — wired at the support doors, not
     here: _fleet_open_ticket (app.py) opens Premium tickets at
     high priority, and the support housekeeping (scheduler.py)
     escalates an unanswered Premium ticket after 4 hours instead
     of 24. This module only carries the shared plan test and the
     escalation-hours constant so both doors agree.

The extras are claimed (is_used = 1) exactly like a lead piece, so
a piece consumed inside a Premium letter can never be served again
to anyone — the per-customer duplicate gate at the send choke point
(delivery_agent_send) then guards the composed letter as a whole,
exactly as it guards a Standard letter. If the composed send fails,
the beats release the extra claims alongside the lead claim (the
L-12 discipline: a failed send burns no stock).

No app imports — stdlib + reservoir_policy only, safe for every
beat copy and for tests (the reservoir_policy pattern).
"""
import datetime
import re

import reservoir_policy as _rp

# The canonical sector list the reservoir serves — mirrors
# scheduler._CANONICAL_TOPICS (the refill job keeps every one of
# these stocked). Kept as a local copy so this module stays
# import-light like reservoir_policy; the two lists are the same
# eleven sectors by design.
SECTORS = ['General', 'Lifestyle', 'Home Renovation', 'Kitchen',
           'Fashion', 'Travel', 'Food', 'Productivity', 'Tech',
           'Health', 'Finance']

# A Deep Dive is a full-length briefing, not a note: at or above
# this many words (issue_grading's feature counter is the measure).
DEEP_DIVE_MIN_WORDS = 500

# Front-of-queue support: an unanswered Premium ticket escalates
# after this many hours (the standard door escalates at 24).
PREMIUM_SUPPORT_ESCALATE_HOURS = 4


def is_premium(plan):
    """True only for the Premium plan itself — trial and every
    other plan receive the standard edition."""
    return str(plan or '').strip().lower() == 'premium'


def sort_targets(subs):
    """FIRST IN LINE: Premium subscribers first, everyone else in
    their existing order (stable sort — no other ordering the
    beats rely on is disturbed)."""
    return sorted(
        subs,
        key=lambda s: 0 if is_premium(
            s.get('plan') if hasattr(s, 'get') else None) else 1)


def rotation_order(lead_topic, on_date):
    """The day's sector rotation: every sector except the lead,
    starting at the day-of-year offset and walking forward. The
    first entry is the day's named second sector; the rest are
    the fallbacks, in order, so a dry sector never costs the
    subscriber his second briefing."""
    others = [s for s in SECTORS
              if s.strip().lower() != str(lead_topic or '').strip().lower()]
    if not others:
        return []
    start = on_date.timetuple().tm_yday % len(others)
    return others[start:] + others[:start]


def _candidates(fetch_all_fn, topic, candidate_limit=200):
    """The claim_one candidate read, shared shape (falls back to
    the older schema without raw_source_data, as claim_one does).
    Fix 3A (2026-12-11): reads the topic's whole shelf — the sector
    name plus the reservoir shelf names reservoir_policy maps it
    to — merged newest-first and deduped by id, the same meeting
    of the two vocabularies claim_one performs."""
    _col_sets = (
        "id, finished_newsletter, raw_source_data, created_at",
        "id, finished_newsletter, created_at",
    )
    for _cols in _col_sets:
        merged = {}
        failed = False
        for _topic in _rp.topic_aliases(topic):
            try:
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
    return []


def claim_extra(fetch_all_fn, lead_topic, on_date, paid_tier=True,
                exclude_ids=(), now=None):
    """Claim the Full Shelf second briefing: walk the day's sector
    rotation and return the first claimable row under the standard
    paid claim rules, skipping anything in exclude_ids (the lead
    piece itself). None only when NO other sector has claimable
    stock — the second briefing is part of the product, so one dry
    sector falls through to the next rather than shorting the
    letter."""
    excluded = set(exclude_ids or ())
    for sector in rotation_order(lead_topic, on_date):
        for row in _candidates(fetch_all_fn, sector):
            if row.get('id') in excluded:
                continue
            if _rp.row_is_claimable(row, paid_tier=paid_tier, now=now):
                row['sector'] = sector
                return row
    return None


def word_count(html):
    """Words in a piece, counted the way issue_grading counts
    piece features: tags stripped, whitespace-split."""
    text = re.sub(r'<[^>]+>', ' ', html or '')
    return len(text.split())


def claim_deep_dive(fetch_all_fn, topic, paid_tier=True,
                    exclude_ids=(), now=None,
                    min_words=DEEP_DIVE_MIN_WORDS):
    """Claim the Sunday Deep Dive: among the sector's claimable
    stock, the LONGEST piece at or above min_words. None when
    nothing clears the bar — the Deep Dive is never padded."""
    excluded = set(exclude_ids or ())
    best = None
    best_words = 0
    for row in _candidates(fetch_all_fn, topic):
        if row.get('id') in excluded:
            continue
        if not _rp.row_is_claimable(row, paid_tier=paid_tier, now=now):
            continue
        words = word_count(row.get('finished_newsletter'))
        if words >= min_words and words > best_words:
            best, best_words = row, words
    if best is not None:
        best['sector'] = topic
    return best


_SECTION_STYLE = (
    "margin-top:34px;padding-top:22px;border-top:2px solid #d97706;")
_HEADER_STYLE = (
    "font-size:11px;text-transform:uppercase;letter-spacing:3px;"
    "color:#fbbf24;font-weight:bold;margin-bottom:4px;")
_TITLE_STYLE = "font-size:17px;font-weight:800;color:#ffffff;margin-bottom:12px;"


def compose_body(lead_html, extras):
    """Append the Premium sections to the lead briefing's HTML.

    extras: a list of dicts {kind: 'wide-shelf'|'deep-dive',
    topic: str, html: str} — each already placeholder-resolved by
    the caller, exactly as the lead was. Returns the composed
    body; with no extras it returns the lead unchanged (a Premium
    letter is never worse than a Standard one)."""
    body = lead_html or ''
    for extra in extras or []:
        kind = extra.get('kind')
        topic = (extra.get('topic') or '').strip()
        if kind == 'deep-dive':
            kicker = 'Sunday Deep Dive'
            title = f'Your {topic} Deep Dive' if topic else 'Your Deep Dive'
        else:
            kicker = 'From the Wider Shelf'
            title = f'{topic} — your second briefing today' if topic \
                else 'Your second briefing today'
        body += (
            f'\n<div class="slv-premium-extra" data-kind="{kind}" '
            f'data-topic="{topic}" style="{_SECTION_STYLE}">'
            f'<div style="{_HEADER_STYLE}">Premium · {kicker}</div>'
            f'<div style="{_TITLE_STYLE}">{title}</div>'
            f'{extra.get("html") or ""}</div>'
        )
    return body


def is_sunday(on_date):
    """The Deep Dive rides the Sunday letter (the beat's dates are
    UTC, like every other date in the delivery machinery)."""
    return on_date.weekday() == 6
