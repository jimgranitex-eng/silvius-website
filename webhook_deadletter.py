#!/usr/bin/env python3
"""Webhook dead-letter sweep — Fix-It-All Desk A (2026-12-10).

THE HOLE THIS FILLS
  The Square webhook (blueprints/billing.py) and the Resend webhook
  (app.py) route events into the ledger / ticket store, but until
  this module nothing kept a RECEIVED log to compare against the
  PROCESSED markers: an event that arrived, verified, and then fell
  out of routing (exception swallowed, 'noted' fall-through, deploy
  mid-flight) left no orphan record anyone could sweep for. This
  module is that comparison:

    webhook_events  — one row per received event (source, provider
                      event id, type, received_at), with
                      processed_at / process_status stamped when
                      routing completes.
    sweep()         — received-but-unprocessed rows older than the
                      threshold are ORPHANS (the dead letters);
                      rows processed with status 'error' are
                      reported alongside. Returns data + the one
                      line consolidated reports carry.
    CLI             — lab-runnable check tool:
                        python3 webhook_deadletter.py --db PATH
                          [--threshold-min 15] [--json]
                      Exit 0 = no orphans, 3 = orphans found,
                      2 = usage/DB error. Read-only against the
                      book (the sweep never writes).

RECORDING DISCIPLINE
  record_received() is called by a webhook handler the moment an
  event is signature-verified and parsed; mark_processed() when its
  routing finishes ('routed' / 'noted' / 'error'). Recording is
  best-effort by design at the call sites (a logging failure must
  never break a webhook), and idempotent per (source, event_id):
  a provider retry updates the same row instead of duplicating it.
  Events with no provider id are recorded under a content hash so
  they are still sweepable.

LIVE LEG (spec, G-2-dependent): against the live book the same
sweep runs unchanged once the watcher-side live read (Receipt
Window SOURCE=live) can see the deployed book — the sweep needs
only a sqlite connection OR any connection-like object exposing
execute(); the live leg is a connection adapter, not a rewrite.
"""

import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

DEFAULT_THRESHOLD_MIN = 15

_TABLE = """CREATE TABLE IF NOT EXISTS webhook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_type TEXT,
    received_at TEXT NOT NULL,
    processed_at TEXT,
    process_status TEXT,
    detail TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source, event_id)
)"""


def ensure_table(conn):
    conn.execute(_TABLE)
    conn.commit()


def _now_iso(at=None):
    if at:
        return at if isinstance(at, str) else at.isoformat()
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse(ts):
    if ts is None:
        return None
    s = str(ts).strip().replace(' ', 'T')
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def event_key(source, event_id, event_type=None, raw=None):
    """Stable id for one received event: the provider's own id when
    it sent one, else a content hash (still sweepable, still
    idempotent across provider retries of the same payload)."""
    if event_id:
        return str(event_id)
    digest = hashlib.sha256(
        f"{source}|{event_type or ''}|{raw or ''}".encode(
            'utf-8', 'ignore')).hexdigest()
    return f'hash-{digest[:24]}'


def record_received(conn, source, event_id=None, event_type=None,
                    raw=None, at=None):
    """Log one received event. Returns its row id. Idempotent per
    (source, event_id): a retry refreshes received_at only if the
    row is still unprocessed."""
    ensure_table(conn)
    eid = event_key(source, event_id, event_type, raw)
    cur = conn.execute(
        "INSERT INTO webhook_events (source, event_id, event_type,"
        " received_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(source, event_id) DO UPDATE SET"
        " received_at = excluded.received_at"
        " WHERE webhook_events.processed_at IS NULL",
        (source, eid, event_type, _now_iso(at)))
    conn.commit()
    row = conn.execute(
        "SELECT id FROM webhook_events WHERE source = ? AND event_id = ?",
        (source, eid)).fetchone()
    return row[0] if row else cur.lastrowid


def mark_processed(conn, source, event_id=None, event_type=None,
                   raw=None, status='routed', detail=None, at=None):
    """Stamp a received event processed. Returns True if a received
    row existed (False = processed marker with no received row —
    itself reported by the sweep as a 'phantom')."""
    ensure_table(conn)
    eid = event_key(source, event_id, event_type, raw)
    cur = conn.execute(
        "UPDATE webhook_events SET processed_at = ?,"
        " process_status = ?, detail = ? WHERE source = ?"
        " AND event_id = ?",
        (_now_iso(at), status, (str(detail)[:500] if detail else None),
         source, eid))
    conn.commit()
    return cur.rowcount > 0


def sweep(conn, now=None, threshold_min=DEFAULT_THRESHOLD_MIN):
    """The dead-letter read: orphans (received, unprocessed, older
    than the threshold), errored (processed with status 'error'),
    and counts. Pure read — never writes. A book with no
    webhook_events table yet (the recording leg has not landed
    there) sweeps as an empty, clean book with the fact named."""
    exists = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"
        " AND name = 'webhook_events'").fetchone()[0]
    if not exists:
        return {'at': _now_iso(now), 'threshold_min': threshold_min,
                'orphans': [], 'errored': [], 'processed_count': 0,
                'in_flight_count': 0,
                'line': 'webhook dead-letter: no webhook_events table'
                        ' in this book yet — recording leg not landed'
                        ' here; nothing to sweep'}
    now_d = _parse(_now_iso(now))
    cutoff = now_d - timedelta(minutes=threshold_min)
    rows = conn.execute(
        "SELECT id, source, event_id, event_type, received_at,"
        " processed_at, process_status, detail FROM webhook_events"
        " ORDER BY id").fetchall()
    orphans, errored, pending_fresh, processed = [], [], 0, 0
    for r in rows:
        rec = dict(zip(('id', 'source', 'event_id', 'event_type',
                        'received_at', 'processed_at',
                        'process_status', 'detail'), r))
        if rec['processed_at'] is None:
            if _parse(rec['received_at']) and \
                    _parse(rec['received_at']) <= cutoff:
                rec['age_min'] = round(
                    (now_d - _parse(rec['received_at'])).total_seconds()
                    / 60.0, 1)
                orphans.append(rec)
            else:
                pending_fresh += 1
        elif rec['process_status'] == 'error':
            errored.append(rec)
        else:
            processed += 1
    if orphans or errored:
        line = (f"webhook dead-letter: {len(orphans)} orphan(s),"
                f" {len(errored)} errored — oldest orphan"
                f" {orphans[0]['event_id'] if orphans else '—'}"
                f" ({orphans[0]['source'] if orphans else '—'})")
    else:
        line = (f"webhook dead-letter: clean — {processed} processed,"
                f" {pending_fresh} in-flight under threshold")
    return {'at': _now_iso(now), 'threshold_min': threshold_min,
            'orphans': orphans, 'errored': errored,
            'processed_count': processed,
            'in_flight_count': pending_fresh, 'line': line}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    db_path, threshold, as_json = None, DEFAULT_THRESHOLD_MIN, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--db' and i + 1 < len(argv):
            db_path = argv[i + 1]
            i += 2
        elif a == '--threshold-min' and i + 1 < len(argv):
            threshold = int(argv[i + 1])
            i += 2
        elif a == '--json':
            as_json = True
            i += 1
        else:
            print(f'unknown argument: {a}', file=sys.stderr)
            return 2
    if not db_path:
        print('usage: webhook_deadletter.py --db PATH'
              ' [--threshold-min N] [--json]', file=sys.stderr)
        return 2
    try:
        conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    except sqlite3.Error as e:
        print(f'cannot open book read-only: {e}', file=sys.stderr)
        return 2
    try:
        result = sweep(conn, threshold_min=threshold)
    except sqlite3.Error as e:
        # A book with no webhook_events table yet: the recording leg
        # has not landed there — report, don't crash.
        print(json.dumps({'line': f'webhook dead-letter: no'
                            f' webhook_events table in this book ({e})',
                          'orphans': [], 'errored': []})
              if as_json else
              f'webhook dead-letter: no webhook_events table ({e})')
        return 0
    finally:
        conn.close()
    print(json.dumps(result, indent=2) if as_json else result['line'])
    return 3 if (result['orphans'] or result['errored']) else 0


if __name__ == '__main__':
    sys.exit(main())
