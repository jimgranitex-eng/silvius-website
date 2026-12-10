"""Retention statistics — the Refund/Retention Metric (James's order
2026-12-10 02:14 ET).

THE DOCTRINE, as ordered:
  * Every metric carries a PERCENTAGE and ships as a PAIR — the
    negative figure (refunds/cancellations %) and the positive figure
    (retained %) — never one without the other.
  * A percentage for one period is a reading, not a statistic. Per
    LRH (HCO PL 16 Dec 1965 II; Basic Management Tools §14, 31 Jul
    1983): "A STATISTIC is a number or amount compared to an earlier
    number or amount of the same thing." So every pair is carried on a
    WEEKLY SERIES, and the CONDITION is read off the series' TREND —
    never off one reading (HCO PL 5 Feb 1970: conditions are assigned
    from the graph; HCO PL 31 Mar 1965: "only on OIC statistics, not
    by rumour or opinion").
  * Retention is its own metric, banded by tenure. A customer of
    three days is not yet a customer; a cancellation at two months is
    its own category; the SILENT STAYER — active for months or years,
    no complaints, few or no reviews — is himself a metric.
  * The curve is adjusted by exactly two customer inputs: (1) his
    review (stars + comment + tags, from issue_grading) and (2) his
    silent retention (he stays and says nothing).

THE CONDITION READ (house operationalization — read this before
quoting it): LRH's slope key (HCO PL 5 May 1971R, Reading Statistics;
Scientology Handbook graph summary) maps graph slope to condition:
steeply down Non-Existence · diagonally down Danger · level or
slightly down Emergency · slightly up Normal · steeply up Affluence ·
a Normal trend maintained in a very, very high range Power (HCO PL
27 Aug 1982 correction: a steep rise NOT maintained is Affluence,
not Power). LRH gives NO numeric angle — "there is no rote method of
fixing a condition by degrees of angle" (HCO PL 28 Sep 1982). The
slope thresholds below are therefore HOUSE PARAMETERS, set once here,
so the machine reads the same way every week; they are not LRH text.
Conditions are assigned to the RETAINED-% statistic (the production
statistic); the refund % is its pair. Danger is also assigned by
EVENT, per the ITSE conditions text: an Emergency that continues too
long becomes Danger (house parameter: 3 consecutive Emergency weeks),
and a single-week plunge (house parameter: >= 5 points) is Danger.

All functions take a DBAPI connection (sqlite3), same discipline as
customer_crm.py — no app imports, read-only, safe for standalone
scripts and consolidated-report jobs. Timestamps are ISO-8601 UTC.
Periods are half-open [start, end) on ISO date strings.
"""

from datetime import date, datetime, timedelta, timezone

import customer_crm as crm
import issue_grading as grading
import refund_queue as rq

# ----------------------------------------------------------------------
# House parameters (NOT LRH text — see module docstring)
# ----------------------------------------------------------------------
SLOPE_STEEP_PP = 2.0        # |slope| >= this (points/week) = "steep"
SLOPE_DIAGONAL_PP = 0.5     # |slope| >= this = a real diagonal
SLOPE_LEVEL_PP = 0.25       # |slope| below this either way = level
POWER_HIGH_RANGE_PCT = 95.0  # retained % at/above = "very high range"
EMERGENCY_TOO_LONG_WEEKS = 3
PLUNGE_PP = 5.0             # one-week drop >= this = Danger by event
TREND_WEEKS = 6             # LRH: the top echelon reads ~six weeks

BANDS = (
    ('not_yet', 0, 30),          # < 30 days: not yet a customer
    ('early', 30, 90),           # 30-90 days (the 2-month cancel lives here)
    ('settling', 90, 180),       # 90-180 days
    ('established', 180, 365),   # 180 days - 1 year
    ('long_stayer', 365, None),  # 1 year+ (Sally at 72 months lives here)
)


def _now_iso(at=None):
    if at is not None:
        return at
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse(ts):
    if ts is None:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
    except ValueError:
        return None


def _days_between(a, b):
    pa, pb = _parse(a), _parse(b)
    if pa is None or pb is None:
        return None
    return (pb - pa).total_seconds() / 86400.0


def _ensure(conn):
    crm.ensure_tables(conn)
    rq.ensure_tables(conn)
    grading.ensure_tables(conn)


def _table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


# ----------------------------------------------------------------------
# The pair — refunds % / retained % for one period
# ----------------------------------------------------------------------

def period_pair(conn, start, end):
    """The pair for [start, end): refunds executed in the period over
    the customers on the books during it, and its complement.

    customers_served = on the books at period start (joined before
    start, not cancelled before start) + joined during the period.
    A refund counts in the period it was EXECUTED (money actually
    returned); a refund ASKED on the 23rd and executed in the period
    counts in that period (James's scenario). Cancellations in the
    period are reported alongside — refunds and cancels are distinct
    exits and are never merged into one number.
    """
    _ensure(conn)
    rows = conn.execute(
        "SELECT join_date, cancelled_at FROM subscribers").fetchall()
    served = 0
    cancels = 0
    for join_date, cancelled_at in rows:
        if join_date is None or join_date >= end:
            continue
        if cancelled_at is not None and cancelled_at < start:
            continue
        served += 1
        if cancelled_at is not None and start <= cancelled_at < end:
            cancels += 1
    refunds = conn.execute(
        "SELECT COUNT(*) FROM refund_requests WHERE status='executed'"
        " AND executed_at >= ? AND executed_at < ?",
        (start, end)).fetchone()[0]
    refund_pct = round(100.0 * refunds / served, 2) if served else None
    retained_pct = (round(100.0 - refund_pct, 2)
                    if refund_pct is not None else None)
    cancel_pct = round(100.0 * cancels / served, 2) if served else None
    return {
        'start': start, 'end': end,
        'customers_served': served,
        'refunds': refunds,
        'refund_pct': refund_pct,
        'retained_pct': retained_pct,
        'cancellations': cancels,
        'cancel_pct': cancel_pct,
    }


def monthly_pair(conn, year, month):
    """The end-of-month configuration James ordered: the pair for one
    calendar month (UTC), computed as a closed period."""
    start = date(year, month, 1)
    end = (date(year + 1, 1, 1) if month == 12
           else date(year, month + 1, 1))
    out = period_pair(conn, start.isoformat(), end.isoformat())
    out['period'] = f'{year:04d}-{month:02d}'
    return out


# ----------------------------------------------------------------------
# Tenure bands + the silent stayer
# ----------------------------------------------------------------------

def _band_of(days):
    if days is None:
        return None
    for name, lo, hi in BANDS:
        if days >= lo and (hi is None or days < hi):
            return name
    return None


def tenure_bands(conn, at=None):
    """Active customers by tenure band, and — separately, because
    James named it its own category — customers who CANCELLED, by the
    band their tenure had reached when they cancelled (a cancel at
    two months lands in 'early', not in a global cancel pile)."""
    _ensure(conn)
    at = _now_iso(at)
    active = {name: 0 for name, _, _ in BANDS}
    cancelled = {name: 0 for name, _, _ in BANDS}
    rows = conn.execute(
        "SELECT join_date, status, cancelled_at FROM subscribers"
    ).fetchall()
    for join_date, status, cancelled_at in rows:
        if status == 'cancelled' and cancelled_at:
            band = _band_of(_days_between(join_date, cancelled_at))
            if band:
                cancelled[band] += 1
        elif status != 'cancelled':
            band = _band_of(_days_between(join_date, at))
            if band:
                active[band] += 1
    return {'at': at, 'active': active, 'cancelled_by_band': cancelled,
            'active_total': sum(active.values())}


def _complaint_subscriber_ids(conn):
    """Subscribers with a complaint signal: a support ticket in the
    complaint class or an escalated ticket, matched by email. Returns
    None when the tickets table is unavailable — the caller must then
    say the complaint leg is UNMEASURED, not zero."""
    if not _table_exists(conn, 'support_tickets'):
        return None
    # Dedicated complaint flag (Desk D): support_tickets.is_complaint,
    # set at intake and backfilled from the proxy — preferred whenever
    # the column exists; the category/escalation proxy remains the
    # fallback for books that predate it.
    _cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(support_tickets)")}
    if 'is_complaint' in _cols:
        rows = conn.execute(
            "SELECT DISTINCT s.id FROM support_tickets t"
            " JOIN subscribers s ON s.email = t.email"
            " WHERE t.is_complaint = 1").fetchall()
    else:
        rows = conn.execute(
            "SELECT DISTINCT s.id FROM support_tickets t"
            " JOIN subscribers s ON s.email = t.email"
            " WHERE t.category = 'complaint' OR t.escalated = 1").fetchall()
    return {r[0] for r in rows}


def silent_stayers(conn, at=None):
    """The silent stayer, counted: ACTIVE, tenure >= 30 days (a
    customer at all, per James), no refund ever requested (any state
    but the owner's strike), no complaint signal. Reviews are NOT
    required and NOT disqualifying — Sally may have left a few, or
    none; silence is about complaints, not about grades."""
    _ensure(conn)
    at = _now_iso(at)
    complaint_ids = _complaint_subscriber_ids(conn)
    refunded_ids = {r[0] for r in conn.execute(
        "SELECT DISTINCT subscriber_id FROM refund_requests"
        " WHERE subscriber_id IS NOT NULL AND status != 'removed'"
    ).fetchall()}
    rows = conn.execute(
        "SELECT id, join_date, status FROM subscribers").fetchall()
    stayers = []
    active_total = 0
    for sid, join_date, status in rows:
        if status == 'cancelled':
            continue
        days = _days_between(join_date, at)
        if days is None or days < 30:
            continue
        active_total += 1
        if sid in refunded_ids:
            continue
        if complaint_ids is not None and sid in complaint_ids:
            continue
        stayers.append(sid)
    return {
        'at': at,
        'count': len(stayers),
        'of_active_30d_plus': active_total,
        'share_pct': (round(100.0 * len(stayers) / active_total, 2)
                      if active_total else None),
        'complaint_signal': ('measured' if complaint_ids is not None
                             else 'UNMEASURED — no support_tickets table'),
        'subscriber_ids': stayers,
    }


# ----------------------------------------------------------------------
# The review signal — adjustment input (1) of (2)
# ----------------------------------------------------------------------

def review_signal(conn, start, end):
    """What the customers SAID in [start, end), from issue_grades:
    volume, average stars, like ratio, and tag pressure (raw counts —
    the profile machinery in issue_grading turns a man's own tags
    into his own curve; this is the house-level read)."""
    _ensure(conn)
    import json
    rows = conn.execute(
        "SELECT stars, liked, tags FROM issue_grades"
        " WHERE created_at >= ? AND created_at < ?",
        (start, end)).fetchall()
    stars = [r[0] for r in rows if r[0] is not None]
    likes = [r[1] for r in rows if r[1] is not None]
    tags = {}
    for _, _, tags_json in rows:
        for t in (json.loads(tags_json) if tags_json else []):
            tags[t] = tags.get(t, 0) + 1
    negative = {t: c for t, c in tags.items() if t in (
        'too_long', 'too_short', 'too_technical', 'too_much_spacing',
        'photo_disliked', 'style_disliked')}
    return {
        'start': start, 'end': end,
        'grades': len(rows),
        'avg_stars': (round(sum(stars) / len(stars), 2) if stars
                      else None),
        'like_ratio': (round(sum(likes) / len(likes), 2) if likes
                       else None),
        'tag_counts': tags,
        'negative_tag_pressure': negative,
    }


# ----------------------------------------------------------------------
# The weekly series + the LRH condition read
# ----------------------------------------------------------------------

def weekly_series(conn, weeks=TREND_WEEKS, at=None):
    """The last `weeks` ISO weeks (UTC, Monday-start) as pair
    readings, oldest first. A week with no customers served carries
    retained_pct None and is skipped by the trend read — LRH: no
    statistic exists where nothing was produced."""
    _ensure(conn)
    at_dt = _parse(_now_iso(at)) or datetime.now(timezone.utc)
    monday = (at_dt - timedelta(days=at_dt.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    out = []
    for i in range(weeks - 1, -1, -1):
        w_start = monday - timedelta(weeks=i)
        w_end = w_start + timedelta(weeks=1)
        pair = period_pair(conn, w_start.strftime('%Y-%m-%dT%H:%M:%SZ'),
                           w_end.strftime('%Y-%m-%dT%H:%M:%SZ'))
        out.append({'week_start': w_start.strftime('%Y-%m-%d'),
                    'retained_pct': pair['retained_pct'],
                    'refund_pct': pair['refund_pct'],
                    'customers_served': pair['customers_served'],
                    'refunds': pair['refunds']})
    return out


def _slope(points):
    """Least-squares slope in points per step, over (index, value)."""
    n = len(points)
    if n < 2:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in points) / den


def assign_condition(series):
    """Read the condition off a weekly series of retained-% readings
    (the slope key + Danger-by-event; thresholds are the house
    parameters at the top of this module, NOT LRH text).

    Returns {condition, slope_pp_per_week, points, basis}. With fewer
    than two measured points there is NO condition — a single reading
    is not a statistic (LRH definition), and the module says so
    instead of inventing one."""
    pts = [(i, w['retained_pct']) for i, w in enumerate(series)
           if w.get('retained_pct') is not None]
    if len(pts) < 2:
        return {'condition': None, 'slope_pp_per_week': None,
                'points': len(pts),
                'basis': 'fewer than two measured weeks — a single'
                         ' reading is not a statistic; no condition'
                         ' can honestly be assigned'}
    slope = _slope(pts)
    last = pts[-1][1]
    # Danger by event: a one-week plunge anywhere in the window.
    plunges = [pts[i + 1][1] - pts[i][1] for i in range(len(pts) - 1)
               if pts[i + 1][0] == pts[i][0] + 1]
    if plunges and min(plunges) <= -PLUNGE_PP:
        return {'condition': 'Danger', 'slope_pp_per_week':
                round(slope, 3), 'points': len(pts),
                'basis': f'event: a one-week plunge of'
                         f' {min(plunges):.1f} points in retained %'}
    if slope <= -SLOPE_STEEP_PP:
        cond, why = 'Non-Existence', 'steeply down'
    elif slope <= -SLOPE_DIAGONAL_PP:
        cond, why = 'Danger', 'diagonally down'
    elif slope < SLOPE_LEVEL_PP:
        cond, why = 'Emergency', 'level or slightly down'
    elif slope < SLOPE_STEEP_PP:
        cond, why = 'Normal', 'slightly up'
    else:
        cond, why = 'Affluence', 'steeply up'
    # Power: a Normal-or-better trend MAINTAINED in a very high range
    # (HCO PL 27 Aug 1982 — a steep rise not maintained is Affluence).
    if (cond in ('Normal', 'Affluence') and len(pts) >= 4
            and all(v >= POWER_HIGH_RANGE_PCT for _, v in pts[-4:])):
        cond, why = ('Power', 'slightly-up-or-better trend maintained'
                              ' in a very high range (>= '
                              f'{POWER_HIGH_RANGE_PCT:.0f}%)')
    # Danger by event: Emergency continued too long. Walk back over
    # the trailing windows: if every shorter trailing window also
    # reads Emergency, the condition has persisted.
    if cond == 'Emergency' and len(pts) >= EMERGENCY_TOO_LONG_WEEKS + 1:
        persisted = True
        for k in range(2, EMERGENCY_TOO_LONG_WEEKS + 1):
            sub = _slope(pts[-k:])
            if sub is None or not (-SLOPE_DIAGONAL_PP < sub
                                   < SLOPE_LEVEL_PP):
                persisted = False
                break
        if persisted:
            return {'condition': 'Danger',
                    'slope_pp_per_week': round(slope, 3),
                    'points': len(pts),
                    'basis': f'event: Emergency (level/slightly-down)'
                             f' continued {EMERGENCY_TOO_LONG_WEEKS}+'
                             f' weeks — Emergency continued too long'
                             f' is Danger'}
    return {'condition': cond, 'slope_pp_per_week': round(slope, 3),
            'points': len(pts),
            'basis': f'trend {why} at {slope:+.2f} points/week over'
                     f' {len(pts)} measured weeks'}


# ----------------------------------------------------------------------
# James's scenario (iii) — the projection the tests reproduce
# ----------------------------------------------------------------------

def project_base(months, new_per_month=100, refund_rate=0.30,
                 mode='base'):
    """Project the customer base month by month. Two honest readings
    of "30 refunds a month":

      mode='cohort' — the 30 refunds are a fixed count drawn from
        that month's NEW cohort only (refund_rate x new_per_month
        people); nobody who survives his first month ever leaves.
      mode='base' — refunds are refund_rate of the WHOLE base served
        that month (start-of-month base + newcomers).

    Returns rows {month, served, refunds, end_base}. Pure math — no
    DB — so James's worked examples are reproducible exactly."""
    rows = []
    base = 0.0
    for m in range(1, months + 1):
        served = base + new_per_month
        if mode == 'cohort':
            refunds = refund_rate * new_per_month
        elif mode == 'base':
            refunds = refund_rate * served
        else:
            raise ValueError(f"unknown mode {mode!r}")
        base = served - refunds
        rows.append({'month': m, 'served': round(served, 2),
                     'refunds': round(refunds, 2),
                     'end_base': round(base, 2)})
    return rows


def equilibrium_base(new_per_month=100, refund_rate=0.30):
    """Where Reading B's base stops growing: the base B where
    refund_rate x (B + new) = new, i.e. B = new/rate - new.
    None when the rate is 0 (the base never stops growing)."""
    if refund_rate <= 0:
        return None
    return round(new_per_month / refund_rate - new_per_month, 2)


def expected_lifetime_months(monthly_exit_rate):
    """Mean lifetime under a constant monthly exit hazard: 1/rate.
    None at a zero rate (lifetime unbounded under the model)."""
    if monthly_exit_rate <= 0:
        return None
    return round(1.0 / monthly_exit_rate, 2)


# ----------------------------------------------------------------------
# The digest — readable data for the consolidated reports
# ----------------------------------------------------------------------

def digest(conn, at=None):
    """One surface, refund-digest style: the current month's pair,
    the weekly trend + condition, the tenure bands, the silent
    stayers, the review signal, and ONE line the consolidated
    reports carry word for word."""
    _ensure(conn)
    at_dt = _parse(_now_iso(at)) or datetime.now(timezone.utc)
    pair = monthly_pair(conn, at_dt.year, at_dt.month)
    series = weekly_series(conn, at=at)
    cond = assign_condition(series)
    bands = tenure_bands(conn, at=at)
    stayers = silent_stayers(conn, at=at)
    month_start = date(at_dt.year, at_dt.month, 1).isoformat()
    nxt = (date(at_dt.year + 1, 1, 1) if at_dt.month == 12
           else date(at_dt.year, at_dt.month + 1, 1)).isoformat()
    reviews = review_signal(conn, month_start, nxt)
    if pair['retained_pct'] is not None:
        trend_txt = (cond['condition'] or 'no condition yet')
        line = (f"Retention {pair['retained_pct']:.1f}%"
                f" (refunds {pair['refund_pct']:.1f}% ·"
                f" {pair['refunds']} of {pair['customers_served']})"
                f" · trend: {trend_txt}"
                f" · silent stayers {stayers['count']}"
                f" ({stayers['share_pct']}%)")
        if reviews['avg_stars'] is not None:
            line += f" · reviews {reviews['avg_stars']}★ avg"
    else:
        line = 'Retention: no customers on the books yet this month'
    return {'pair': pair, 'series': series, 'condition': cond,
            'bands': bands, 'silent_stayers': stayers,
            'review_signal': reviews, 'line': line}
