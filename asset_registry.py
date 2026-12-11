#!/usr/bin/env python3
"""Asset Registry — the Asset-ID + Similarity Law (James, 2026-12-08).

Every asset this machine prints, uses, takes in, or sends out carries:
  - an ID number (``SLV-A-000001`` for issued-side assets,
    ``SLV-IN-000001`` for intake material), sequential, never reused;
  - a timestamp and an activity record (what it is, where it came from,
    its forensic scan values, when it was issued, to whom it went);
  - a forensic scan — for text, the canonical-text key (the same
    canonicalisation as the F-3 guard: entities unescaped, whitespace
    collapsed, SHA-256) plus a word-shingle fingerprint for near-exact
    detection; for images, a SHA-256 of the bytes AND a perceptual
    dHash (ffmpeg decode -> 9x8 grayscale -> difference hash), the
    "X-ray" reading of the picture.

THE GATE (at issue time): before an asset is issued, its scans are
compared against every asset already ISSUED. A 100% match — identical
text scan, near-exact text (shingle Jaccard >= NEAR_EXACT_JACCARD),
identical image bytes, or a perceptually identical image (dHash
distance 0) — BLOCKS the issue, fail-closed, and the block is recorded
in the activity log under BOTH asset IDs. Two assets cannot enter the
world on the same scan, the way two people cannot enter on the same
ID. The one exception is a storyline: an asset registered as a series
continuation carries its chain ID openly, and a collision inside its
own chain is a continuation, not a duplicate.

Text and image are scanned SEPARATELY: changing the hero photo can no
longer launder a duplicate text, and changing the text can no longer
launder a duplicate photo (the reservoir's vary-the-hero trick).

THE LEGAL POLICY (scripts/legal_gate_check.py, wired in here): a
publisher lead image is never displayed or rehosted — an edition whose
images include an external image that is neither a recorded Unsplash
photo nor a rights-manifested house file fails the policy check;
verbatim-republication stock (source_kind 'scraped-full-text') fails
it too. Digest + attribute is the only lawful text mode.

All functions take a DBAPI connection (sqlite3). No app imports — safe
for standalone scripts and for app.py alike (same discipline as
issue_identity.py).

PORT NOTE (2026-12-08, v2-hangar): this module is the deployed-lineage
port of the lab build's registry (CURATION-FIX-2026-12-08 §6.1), logic
unchanged. Hangar-side adaptations live at the call sites, not here:
app.py opens connections through db.get_connection (this tree's
discipline), the send-path hook sits in delivery_agent_send after the
legal-footer step, the intake wiring sits in validate_and_select_image,
and the GLOBAL_IMAGE_MAP selector is gated on the asset_rights table
seeded from asset_rights_seed.json (RIGHTS-MANIFEST-2026-12-08).
"""

import hashlib
import html as _html
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone

NEAR_EXACT_JACCARD = 0.98
# James's likeness line (2026-12-10 02:02 ET, "for now"): two pieces
# whose text scans are ALIKE_JACCARD or more alike ARE the same letter
# — the second is refused to a customer who already received the
# first (T360-3), and reservoir texts at or over the line are marked
# as one same-product cluster in the registry.
ALIKE_JACCARD = 0.90
SHINGLE_N = 5

# ---------------------------------------------------------------------
# Canonicalisation + scans
# ---------------------------------------------------------------------

def canonical_text(html_text):
    """Canonical text form — identical discipline to the F-3 guard
    (app._canonical_text_key / issue_identity.canonical_issue_text,
    minus the hero): entities unescaped, whitespace collapsed."""
    t = _html.unescape(html_text or "")
    return re.sub(r"\s+", " ", t).strip()


def text_scan(html_text):
    """The text's forensic scan: canonical SHA-256 key + shingle set.

    Returns {'key': sha256 hex, 'words': int, 'shingles': set[int]}.
    """
    canon = canonical_text(html_text)
    key = hashlib.sha256(canon.encode("utf-8")).hexdigest()
    words = canon.lower().split()
    shingles = set()
    if len(words) >= SHINGLE_N:
        for i in range(len(words) - SHINGLE_N + 1):
            gram = " ".join(words[i:i + SHINGLE_N])
            shingles.add(int(hashlib.sha256(gram.encode("utf-8")).hexdigest()[:8], 16))
    elif words:
        shingles.add(int(hashlib.sha256(canon.lower().encode("utf-8")).hexdigest()[:8], 16))
    return {"key": key, "words": len(words), "shingles": shingles}


def _shingles_to_blob(shingles):
    return json.dumps(sorted(shingles))


def _shingles_from_blob(blob):
    if not blob:
        return set()
    try:
        return set(json.loads(blob))
    except Exception:
        return set()


def shingle_jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if not inter:
        return 0.0
    return inter / float(len(a | b))


def _dhash_from_raw(raw, width=9, height=8):
    """64-bit difference hash from 9x8 grayscale raw bytes."""
    if not raw or len(raw) < width * height:
        return None
    bits = []
    for row in range(height):
        base = row * width
        for col in range(width - 1):
            bits.append(1 if raw[base + col] > raw[base + col + 1] else 0)
    value = 0
    for b in bits:
        value = (value << 1) | b
    return "%016x" % value


def _dhash_of_bytes(data):
    """Perceptual dHash of image bytes via ffmpeg decode (stdlib only —
    no PIL in the instance venv). Returns hex string or None."""
    if not data:
        return None
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".img")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        out = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", tmp, "-vf",
             "scale=9:8,format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=20)
        if out.returncode != 0 or len(out.stdout) < 72:
            return None
        return _dhash_from_raw(out.stdout[:72])
    except Exception:
        return None
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except Exception:
                pass


def image_scan(ref, base_dir=None):
    """The image's forensic scan.

    ref may be a local path (absolute, or relative to base_dir / CWD),
    a site-relative path ('static/hero/x.webp', '/static/...'), or an
    http(s) URL. Returns a dict:
      {'ref', 'kind': 'file'|'url'|'none', 'sha256', 'dhash',
       'scan_kind': 'bytes'|'url-key'|'none', 'photo_id'}
    'bytes' scans carry the true X-ray (byte hash + perceptual hash).
    A URL whose bytes cannot be fetched falls back to a 'url-key'
    scan over the canonical photo identity — recorded as such, never
    dressed up as a byte scan.
    """
    result = {"ref": ref or "", "kind": "none", "sha256": None,
              "dhash": None, "scan_kind": "none", "photo_id": None}
    if not ref:
        return result
    ref = str(ref).strip()
    m = re.search(r"(photo-[0-9a-zA-Z\-]+)", ref)
    if m:
        result["photo_id"] = m.group(1)
    data = None
    if ref.startswith(("http://", "https://")):
        result["kind"] = "url"
        try:
            import requests  # instance venv carries requests
            r = requests.get(ref, timeout=10)
            if r.ok and r.content:
                data = r.content
        except Exception:
            data = None
        if data is None:
            canon = result["photo_id"] or ref.split("?")[0]
            result["sha256"] = hashlib.sha256(canon.encode("utf-8")).hexdigest()
            result["scan_kind"] = "url-key"
            return result
    else:
        result["kind"] = "file"
        path = ref
        if path.startswith("/"):
            path = path[1:] if base_dir else path
        candidates = []
        if base_dir:
            candidates.append(os.path.join(base_dir, path))
        candidates.append(path)
        candidates.append(ref)
        for cand in candidates:
            try:
                if cand and os.path.isfile(cand):
                    with open(cand, "rb") as fh:
                        data = fh.read()
                    break
            except Exception:
                continue
        if data is None:
            result["scan_kind"] = "none"
            return result
    result["sha256"] = hashlib.sha256(data).hexdigest()
    result["dhash"] = _dhash_of_bytes(data)
    result["scan_kind"] = "bytes"
    return result


def image_scans_match(a, b):
    """'exact' (identical bytes), 'perceptual' (dHash distance 0 —
    the same picture re-encoded), or None."""
    if not a or not b:
        return None
    if a.get("sha256") and b.get("sha256") and a["sha256"] == b["sha256"] \
            and a.get("scan_kind") == b.get("scan_kind") == "bytes":
        return "exact"
    if a.get("dhash") and b.get("dhash") and a["dhash"] == b["dhash"]:
        return "perceptual"
    if a.get("scan_kind") == "url-key" and b.get("scan_kind") == "url-key" \
            and a.get("photo_id") and a["photo_id"] == b.get("photo_id"):
        return "exact"
    return None


def hamming_hex(a, b):
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception:
        return None


# ---------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS asset_counters (
           counter TEXT PRIMARY KEY, value INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS asset_registry (
           asset_id TEXT PRIMARY KEY,
           kind TEXT NOT NULL,               -- issue | intake | image | text
           reservoir_id INTEGER,
           issue_no INTEGER,
           topic TEXT,
           title TEXT,
           source_kind TEXT,                 -- house-synthesis | house-generated |
                                             -- unsplash | scraped-full-text | publisher | unknown
           source_ref TEXT,                  -- where it came from (URL / file / blueprint note)
           rights_ref TEXT,                  -- rights-manifest key, when one covers it
           text_key TEXT,
           text_words INTEGER,
           text_shingles TEXT,
           image_ref TEXT,
           image_sha256 TEXT,
           image_dhash TEXT,
           image_scan_kind TEXT,
           storyline_chain TEXT,
           storyline_of TEXT,
           status TEXT NOT NULL DEFAULT 'registered',  -- registered | issued | blocked | intake
           created_at TEXT NOT NULL,
           issued_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS asset_activity (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           asset_id TEXT NOT NULL,
           ts TEXT NOT NULL,
           actor TEXT,
           action TEXT NOT NULL,             -- registered | issued | blocked_issue |
                                             -- block_event | delivered | intake |
                                             -- storyline_continuation | rights_recorded |
                                             -- refused_duplicate_customer |
                                             -- refused_alike_customer
           detail TEXT,
           counterparty_asset_id TEXT,
           subscriber TEXT,
           delivery_log_id INTEGER)""",
    """CREATE TABLE IF NOT EXISTS asset_rights (
           ref_key TEXT PRIMARY KEY,         -- file path | unsplash photo id | domain
           kind TEXT NOT NULL,               -- house-image | unsplash | publisher
           licence TEXT,
           basis TEXT,
           manifest_ref TEXT,
           recorded_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS asset_text_clusters (
           text_key TEXT PRIMARY KEY,
           cluster_id TEXT NOT NULL,         -- SLV-CLU-000001: the same-product
                                             -- cluster this text belongs to
           cluster_size INTEGER NOT NULL,    -- distinct texts in the cluster
           threshold REAL NOT NULL,          -- the likeness line applied
           computed_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS idx_asset_text_key ON asset_registry(text_key)",
    "CREATE INDEX IF NOT EXISTS idx_cluster_id ON asset_text_clusters(cluster_id)",
    "CREATE INDEX IF NOT EXISTS idx_asset_status ON asset_registry(status)",
    "CREATE INDEX IF NOT EXISTS idx_activity_asset ON asset_activity(asset_id)",
)


def ensure_tables(conn):
    """Create the registry tables if missing. Commits ONLY when a
    table was actually created — on the hot path this is a read-only
    check, so callers batching their own transactions (backfill) are
    never force-committed mid-batch."""
    existing = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    if {"asset_counters", "asset_registry", "asset_activity",
            "asset_rights", "asset_text_clusters"} <= existing:
        return
    for stmt in SCHEMA:
        conn.execute(stmt)
    conn.commit()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _next_id(conn, prefix, counter):
    conn.execute(
        "INSERT INTO asset_counters (counter, value) VALUES (?, 1) "
        "ON CONFLICT(counter) DO UPDATE SET value = value + 1", (counter,))
    row = conn.execute(
        "SELECT value FROM asset_counters WHERE counter = ?", (counter,)).fetchone()
    return "%s%06d" % (prefix, row[0])


def _activity(conn, asset_id, action, detail=None, counterparty=None,
              subscriber=None, delivery_log_id=None, actor="asset-registry"):
    conn.execute(
        "INSERT INTO asset_activity (asset_id, ts, actor, action, detail,"
        " counterparty_asset_id, subscriber, delivery_log_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (asset_id, _now(), actor, action, detail, counterparty,
         subscriber, delivery_log_id))


def _row_to_asset(row):
    if row is None:
        return None
    cols = ["asset_id", "kind", "reservoir_id", "issue_no", "topic", "title",
            "source_kind", "source_ref", "rights_ref", "text_key", "text_words",
            "text_shingles", "image_ref", "image_sha256", "image_dhash",
            "image_scan_kind", "storyline_chain", "storyline_of", "status",
            "created_at", "issued_at"]
    if isinstance(row, dict):
        return row
    try:
        return dict(row)  # sqlite3.Row (app.py's get_db sets row_factory)
    except Exception:
        pass
    return dict(zip(cols, row))


_SELECT = ("SELECT asset_id, kind, reservoir_id, issue_no, topic, title,"
           " source_kind, source_ref, rights_ref, text_key, text_words,"
           " text_shingles, image_ref, image_sha256, image_dhash,"
           " image_scan_kind, storyline_chain, storyline_of, status,"
           " created_at, issued_at FROM asset_registry")


def get_asset(conn, asset_id):
    return _row_to_asset(conn.execute(
        _SELECT + " WHERE asset_id = ?", (asset_id,)).fetchone())


def get_asset_by_reservoir(conn, reservoir_id):
    return _row_to_asset(conn.execute(
        _SELECT + " WHERE reservoir_id = ? ORDER BY created_at ASC LIMIT 1",
        (reservoir_id,)).fetchone())


# ---------------------------------------------------------------------
# Registration (scan-in)
# ---------------------------------------------------------------------

def _chain_covers(chain, storyline_of, self_id, other):
    """Storyline coverage: the collision is a continuation, not a
    duplicate, when the candidate openly continues the collided asset
    (storyline_of), the collided asset continues the candidate, or
    both carry the same chain ID."""
    if storyline_of and other.get("asset_id") == storyline_of:
        return True
    if self_id and other.get("storyline_of") and other["storyline_of"] == self_id:
        return True
    if chain and other.get("storyline_chain") == chain:
        return True
    return False


def find_text_collision(conn, text_key, shingles, exclude_asset_id=None,
                        issued_only=False, near=True, statuses=None):
    """Return (asset_dict, match_kind) for a text collision, else None.
    match_kind: 'exact' | 'near-exact'. near=False skips the shingle
    scan (bulk backfill path — exact-key grouping is the census
    measure; near-exact is enforced at issue time). statuses limits
    colliders to the given registry statuses (registration ignores
    'blocked' records — a blocked asset never issues, so it cannot be
    entered on)."""
    sql = _SELECT + " WHERE text_key = ?"
    params = [text_key]
    if issued_only:
        sql += " AND status = 'issued'"
    if statuses:
        sql += " AND status IN (%s)" % ",".join("?" * len(statuses))
        params.extend(statuses)
    if exclude_asset_id:
        sql += " AND asset_id != ?"
        params.append(exclude_asset_id)
    row = conn.execute(sql, params).fetchone()
    if row:
        return _row_to_asset(row), "exact"
    if shingles and near:
        sql = _SELECT + " WHERE text_key IS NOT NULL"
        if issued_only:
            sql += " AND status = 'issued'"
        if statuses:
            sql += " AND status IN (%s)" % ",".join("?" * len(statuses))
        if exclude_asset_id:
            sql += " AND asset_id != ?"
            params2 = [exclude_asset_id]
        else:
            params2 = []
        if statuses:
            params2 = list(statuses) + params2
        for row in conn.execute(sql, params2).fetchall():
            other = _row_to_asset(row)
            jac = shingle_jaccard(shingles, _shingles_from_blob(other.get("text_shingles")))
            if jac >= NEAR_EXACT_JACCARD:
                return other, "near-exact (jaccard %.3f)" % jac
    return None


def find_image_collision(conn, scan, exclude_asset_id=None, issued_only=False,
                         statuses=None):
    """Return (asset_dict, match_kind) for an image collision, else None."""
    if not scan or scan.get("scan_kind") == "none":
        return None
    # Fast path: indexed equality on the byte hash / perceptual hash.
    for col, val, mk in (("image_sha256", scan.get("sha256"), "exact"),
                         ("image_dhash", scan.get("dhash"), "perceptual")):
        if not val:
            continue
        sql = _SELECT + " WHERE %s = ?" % col
        params = [val]
        if issued_only:
            sql += " AND status = 'issued'"
        if statuses:
            sql += " AND status IN (%s)" % ",".join("?" * len(statuses))
            params.extend(statuses)
        if exclude_asset_id:
            sql += " AND asset_id != ?"
            params.append(exclude_asset_id)
        row = conn.execute(sql, params).fetchone()
        if row:
            other = _row_to_asset(row)
            if col == "image_sha256" and other.get("image_scan_kind") != scan.get("scan_kind"):
                continue  # a url-key hash never equals a byte hash in meaning
            return other, mk
    sql = _SELECT + " WHERE (image_sha256 IS NOT NULL OR image_dhash IS NOT NULL)"
    if issued_only:
        sql += " AND status = 'issued'"
    if statuses:
        sql += " AND status IN (%s)" % ",".join("?" * len(statuses))
    params = list(statuses) if statuses else []
    if exclude_asset_id:
        sql += " AND asset_id != ?"
        params.append(exclude_asset_id)
    for row in conn.execute(sql, params).fetchall():
        other = _row_to_asset(row)
        other_scan = {"sha256": other.get("image_sha256"),
                      "dhash": other.get("image_dhash"),
                      "scan_kind": other.get("image_scan_kind"),
                      "photo_id": None}
        m = re.search(r"(photo-[0-9a-zA-Z\-]+)", other.get("image_ref") or "")
        if m:
            other_scan["photo_id"] = m.group(1)
        kind = image_scans_match(scan, other_scan)
        if kind:
            return other, kind
    return None


def register_asset(conn, kind="issue", reservoir_id=None, issue_no=None,
                   topic=None, title=None, text_html=None, image_ref=None,
                   source_kind="unknown", source_ref=None, rights_ref=None,
                   storyline_chain=None, storyline_of=None,
                   base_dir=None, actor="asset-registry", commit=True,
                   near_exact=True, image_scan_override=None,
                   check_image_collision=True):
    """Scan an asset in: assign its ID, compute its forensic scans,
    record the activity. Collision policy at registration: a text or
    image scan that matches an already-registered DIFFERENT asset is
    recorded as status 'blocked' (it may not be issued as a distinct
    asset) unless the storyline chain covers it. Returns a dict:
    {'asset_id', 'status', 'blocked_by', 'reason'}."""
    ensure_tables(conn)
    scan_t = text_scan(text_html) if text_html else {"key": None, "words": 0, "shingles": set()}
    if image_scan_override is not None:
        scan_i = image_scan_override
    elif image_ref:
        scan_i = image_scan(image_ref, base_dir=base_dir)
    else:
        scan_i = {"sha256": None, "dhash": None, "scan_kind": "none", "ref": image_ref or ""}
    prefix = "SLV-IN-" if kind == "intake" else "SLV-A-"
    counter = "intake" if kind == "intake" else "asset"
    asset_id = _next_id(conn, prefix, counter)
    status = "intake" if kind == "intake" else "registered"
    blocked_by, reason = None, None

    if kind != "intake":
        hit = None
        if scan_t["key"]:
            hit = find_text_collision(conn, scan_t["key"], scan_t["shingles"],
                                      near=near_exact, statuses=("registered", "issued"))
            if hit:
                hit, mk = hit
                if not _chain_covers(storyline_chain, storyline_of, None, hit):
                    blocked_by, reason = hit["asset_id"], "text %s match with %s" % (mk, hit["asset_id"])
                else:
                    hit = None
        if not blocked_by and check_image_collision and scan_i.get("scan_kind") != "none":
            hit = find_image_collision(conn, scan_i, statuses=("registered", "issued"))
            if hit:
                hit, mk = hit
                if not _chain_covers(storyline_chain, storyline_of, None, hit):
                    blocked_by, reason = hit["asset_id"], "image %s match with %s" % (mk, hit["asset_id"])
        if blocked_by:
            status = "blocked"

    conn.execute(
        "INSERT INTO asset_registry (asset_id, kind, reservoir_id, issue_no,"
        " topic, title, source_kind, source_ref, rights_ref, text_key,"
        " text_words, text_shingles, image_ref, image_sha256, image_dhash,"
        " image_scan_kind, storyline_chain, storyline_of, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (asset_id, kind, reservoir_id, issue_no, topic, title, source_kind,
         source_ref, rights_ref, scan_t["key"], scan_t["words"],
         _shingles_to_blob(scan_t["shingles"]) if scan_t["shingles"] else None,
         image_ref, scan_i.get("sha256"), scan_i.get("dhash"),
         scan_i.get("scan_kind"), storyline_chain, storyline_of, status, _now()))
    _activity(conn, asset_id, "intake" if kind == "intake" else "registered",
              detail="source_kind=%s source_ref=%s" % (source_kind, source_ref),
              actor=actor)
    if blocked_by:
        _activity(conn, asset_id, "blocked_issue",
                  detail="registration collision: %s" % reason,
                  counterparty=blocked_by, actor=actor)
        _activity(conn, blocked_by, "block_event",
                  detail="registration collision from %s: %s" % (asset_id, reason),
                  counterparty=asset_id, actor=actor)
    if storyline_of:
        _activity(conn, asset_id, "storyline_continuation",
                  detail="continues %s (chain %s)" % (storyline_of, storyline_chain),
                  counterparty=storyline_of, actor=actor)
    if commit:
        conn.commit()
    return {"asset_id": asset_id, "status": status,
            "blocked_by": blocked_by, "reason": reason}


# ---------------------------------------------------------------------
# The issue gate
# ---------------------------------------------------------------------

def gate_issue(conn, asset_id, actor="asset-gate"):
    """Decide whether an asset may be issued NOW.

    Already-issued asset -> allowed (later deliveries are activity,
    not new issues). Registered asset -> its scans are compared
    against every ISSUED asset: a 100%/near-exact text match or an
    identical/perceptually-identical image match BLOCKS the issue
    (fail-closed) and is recorded under BOTH asset IDs, unless the
    storyline chain covers the collision. On a pass the asset is
    marked issued with its timestamp.
    Returns (allowed: bool, reason: str)."""
    ensure_tables(conn)
    asset = get_asset(conn, asset_id)
    if not asset:
        return (False, "REJECTED: no such asset %s — fail-closed." % asset_id)
    if asset["status"] == "issued":
        return (True, "already issued %s (issued_at %s)" % (asset_id, asset.get("issued_at")))
    if asset["status"] == "blocked":
        return (False, "REJECTED: asset %s is blocked at registration (duplicate scan)." % asset_id)
    if asset["status"] == "intake":
        return (False, "REJECTED: intake asset %s is not an issuable asset." % asset_id)

    chain = asset.get("storyline_chain")
    if asset.get("text_key"):
        hit = find_text_collision(
            conn, asset["text_key"],
            _shingles_from_blob(asset.get("text_shingles")),
            exclude_asset_id=asset_id, issued_only=True)
        if hit:
            other, mk = hit
            if not _chain_covers(chain, asset.get("storyline_of"), asset_id, other):
                _activity(conn, asset_id, "blocked_issue",
                          detail="issue gate: text %s match with issued %s" % (mk, other["asset_id"]),
                          counterparty=other["asset_id"], actor=actor)
                _activity(conn, other["asset_id"], "block_event",
                          detail="issue gate: %s blocked on text %s match" % (asset_id, mk),
                          counterparty=asset_id, actor=actor)
                conn.commit()
                return (False, "REJECTED: text %s match with already-issued %s — "
                               "the same text cannot be issued twice (Asset-ID + "
                               "Similarity Law)." % (mk, other["asset_id"]))
            _activity(conn, asset_id, "storyline_continuation",
                      detail="text match inside chain %s with %s" % (chain, other["asset_id"]),
                      counterparty=other["asset_id"], actor=actor)
    if asset.get("image_sha256") or asset.get("image_dhash"):
        scan_i = {"sha256": asset.get("image_sha256"), "dhash": asset.get("image_dhash"),
                  "scan_kind": asset.get("image_scan_kind"), "photo_id": None}
        m = re.search(r"(photo-[0-9a-zA-Z\-]+)", asset.get("image_ref") or "")
        if m:
            scan_i["photo_id"] = m.group(1)
        hit = find_image_collision(conn, scan_i, exclude_asset_id=asset_id, issued_only=True)
        if hit:
            other, mk = hit
            if not _chain_covers(chain, asset.get("storyline_of"), asset_id, other):
                _activity(conn, asset_id, "blocked_issue",
                          detail="issue gate: image %s match with issued %s" % (mk, other["asset_id"]),
                          counterparty=other["asset_id"], actor=actor)
                _activity(conn, other["asset_id"], "block_event",
                          detail="issue gate: %s blocked on image %s match" % (asset_id, mk),
                          counterparty=asset_id, actor=actor)
                conn.commit()
                return (False, "REJECTED: image %s match with already-issued %s — "
                               "the same picture cannot be issued twice (Asset-ID + "
                               "Similarity Law)." % (mk, other["asset_id"]))
            _activity(conn, asset_id, "storyline_continuation",
                      detail="image match inside chain %s with %s" % (chain, other["asset_id"]),
                      counterparty=other["asset_id"], actor=actor)

    conn.execute("UPDATE asset_registry SET status = 'issued', issued_at = ? WHERE asset_id = ?",
                 (_now(), asset_id))
    _activity(conn, asset_id, "issued", detail="issue gate passed", actor=actor)
    conn.commit()
    return (True, "issued %s" % asset_id)


def record_delivery(conn, asset_id, subscriber=None, delivery_log_id=None,
                    actor="delivery", send_key=None):
    ensure_tables(conn)
    detail = "delivery recorded"
    if send_key:
        # The logical-send key lets the CC-1 duplicate check tell an
        # identical retry of THIS send (same key — the provider's
        # idempotency dedupe owns it) from a new serve of the same
        # piece (different key — refused).
        detail += "; send_key=%s" % send_key
    _activity(conn, asset_id, "delivered", detail=detail,
              subscriber=subscriber, delivery_log_id=delivery_log_id, actor=actor)
    conn.commit()


# ---------------------------------------------------------------------
# The send gate (moved from app.py:_asset_gate_for_send, 2026-12-10,
# CC-5 — so BOTH send paths, app.py and delivery.py, run the one
# implementation instead of the parallel copy running ungated)
# ---------------------------------------------------------------------

def gate_for_send(conn, subject, html_content, source_kind=None,
                  paid_tier=False, reservoir_id=None):
    """Asset-ID + Similarity gate for one outgoing edition (curation port,
    2026-12-08 — CURATION-FIX §6.1 adapted to the send choke point).
    Find-or-register the asset behind the exact HTML being sent, run the
    legal policy check, then the issue gate. Returns (ok, reason,
    asset_id). Callers wrap registry errors as refusals (fail-closed,
    the legal gate's discipline).

    CC-7 (Fix-it-all Desk C, 2026-12-10): the piece's source_kind is
    classified by reservoir_policy (or supplied by the caller) and
    STAMPED into the registry record — replacing the blanket
    'house-synthesis' the send path used for everything. An INVENTED
    class (fallback paragraphs, refill-tank briefings, stockpile
    tidbits, or a piece carrying the fixed Ribeye insert) is REFUSED
    for a paid-tier recipient (paid_tier=True); for other tiers it
    passes the stamp and is labelled via reservoir_policy's
    ON_PIECE_LABELS at the render sites."""
    ensure_tables(conn)
    try:
        import reservoir_policy as _rp
        _classified = source_kind or _rp.classify_piece(html_content)
        if _rp.contains_fixed_insert(html_content) and not _rp.is_invented(_classified):
            _classified = _rp.INVENTED_FIXED_INSERT
    except Exception:
        _classified = source_kind or 'house-synthesis'
    _invented = False
    try:
        import reservoir_policy as _rp2
        _invented = _rp2.is_invented(_classified) or _rp2.contains_fixed_insert(html_content)
    except Exception:
        pass
    # The data shape embeds the hero <img> inside the edition HTML (the
    # lab keeps it in a separate hero_image_url field). Text identity
    # must therefore be scanned with image tags stripped, or changing
    # the hero would mint a new text key and launder a duplicate — the
    # exact trick the law kills. The image scan runs separately on the
    # hero ref, as designed.
    text_identity_html = re.sub(r"<img[^>]*>", "", html_content or "")
    scan_t = text_scan(text_identity_html)
    existing = conn.execute(
        "SELECT asset_id FROM asset_registry WHERE text_key = ? ORDER BY created_at ASC LIMIT 1",
        (scan_t["key"],)).fetchone()
    img_srcs = _IMG_SRC_RE.findall(html_content or '')
    hero = img_srcs[0] if img_srcs else None
    asset_id = None
    if existing:
        # Pair discipline: the asset is text+image together. Same text
        # with a DIFFERENT hero is not this asset — it goes through
        # registration, where the text collision blocks it.
        stored = get_asset(conn, existing[0])
        cur_scan = image_scan(hero) if hero else {"sha256": None, "dhash": None, "scan_kind": "none", "photo_id": None}
        stored_scan = {"sha256": stored.get("image_sha256"), "dhash": stored.get("image_dhash"),
                       "scan_kind": stored.get("image_scan_kind"), "photo_id": None}
        _m = re.search(r"(photo-[0-9a-zA-Z\-]+)", stored.get("image_ref") or "")
        if _m:
            stored_scan["photo_id"] = _m.group(1)
        same_image = (not hero and not stored.get("image_ref")) or \
            image_scans_match(cur_scan, stored_scan) is not None
        if same_image:
            asset_id = existing[0]
            # CC-7 stamp: an invented classification is more specific
            # than the generic classes earlier sends may have recorded.
            try:
                import reservoir_policy as _rp3
                if _rp3.is_invented(_classified):
                    conn.execute(
                        "UPDATE asset_registry SET source_kind = ? WHERE asset_id = ?",
                        (_classified, asset_id))
                    conn.commit()
            except Exception:
                pass
            # CC-4 (Desk D): an asset first registered without its
            # content link keeps reservoir_id NULL forever unless a
            # later send that KNOWS the row backfills it — do that
            # here so the ID resolves to the actual content row.
            if reservoir_id is not None and not stored.get('reservoir_id'):
                try:
                    conn.execute(
                        "UPDATE asset_registry SET reservoir_id = ?"
                        " WHERE asset_id = ? AND reservoir_id IS NULL",
                        (reservoir_id, asset_id))
                    conn.commit()
                except Exception:
                    pass
        else:
            reg = register_asset(
                conn, kind='issue', title=subject, text_html=text_identity_html,
                image_ref=hero, source_kind=_classified,
                reservoir_id=reservoir_id,
                source_ref='delivery_agent_send', actor='asset-gate')
            return (False, reg['reason'] or 'text/image pair does not match the registered asset', reg['asset_id'])
    if asset_id is None:
        reg = register_asset(
            conn, kind='issue', title=subject, text_html=text_identity_html,
            image_ref=hero, source_kind=_classified,
            reservoir_id=reservoir_id,
            source_ref='delivery_agent_send', actor='asset-gate')
        asset_id = reg['asset_id']
        if reg['status'] == 'blocked':
            return (False, reg['reason'], asset_id)
    if _invented and paid_tier:
        _activity(conn, asset_id, "refused_invented_paid",
                  detail="source_kind=%s excluded from paid-tier issues (CC-7)" % _classified,
                  actor='asset-gate')
        conn.commit()
        return (False, "invented class %s excluded from paid-tier issues (CC-7)" % _classified, asset_id)
    ok, reason = legal_policy_check(html_content, conn=conn)
    if not ok:
        return (False, reason, asset_id)
    allowed, greason = gate_issue(conn, asset_id, actor='asset-gate')
    if not allowed:
        return (False, greason, asset_id)
    return (True, greason, asset_id)


# ---------------------------------------------------------------------
# Per-customer no-duplicates guarantee (CC-1, 2026-12-10 — James's
# Code-Equals-Content order: never serve the same piece twice to the
# same customer)
# ---------------------------------------------------------------------

def logical_send_key(recipient, subject, html_content):
    """The identity of ONE logical send: recipient + subject + the exact
    HTML as authored (pre-footer). The send paths derive the Resend
    Idempotency-Key from the same triple, so an identical retry of a
    proven send carries the same key, while any genuinely new serve of
    the same piece (an admin resend under a new subject, a sibling
    reservoir copy rendered with a new date/token) carries a different
    one."""
    import hashlib
    return hashlib.sha256(
        f"{recipient}|{subject}|{html_content}".encode('utf-8', 'ignore')
    ).hexdigest()


def _send_key_from_detail(detail):
    if not detail:
        return None
    m = re.search(r"send_key=([0-9a-f]{64})", detail)
    return m.group(1) if m else None


def find_prior_delivery(conn, asset_id, subscriber):
    """The earliest recorded 'delivered' activity row for
    (asset_id, subscriber), or None. The returned dict carries the
    original delivery's activity id, timestamp, delivery_log_id and
    logical-send key (None for rows written before send keys were
    recorded — those count as a different logical send)."""
    ensure_tables(conn)
    row = conn.execute(
        "SELECT id, ts, delivery_log_id, detail FROM asset_activity"
        " WHERE asset_id = ? AND subscriber = ? AND action = 'delivered'"
        " ORDER BY id ASC LIMIT 1", (asset_id, subscriber)).fetchone()
    if row is None:
        return None
    vals = list(row)
    return {"activity_id": vals[0], "ts": vals[1],
            "delivery_log_id": vals[2],
            "send_key": _send_key_from_detail(vals[3])}


def already_recorded_for_send_key(conn, asset_id, subscriber, send_key):
    """True when a 'delivered' activity row already exists for this
    exact logical send key (Fix Wave 2 — simulation-dedupe parity,
    Fire-Drills 2026-12-10). Production's duplicate_serve_check
    treats a same-key retry as already-proven and lets it proceed;
    the RECORD of that send must obey the same rule, or a simulated
    re-run of one logical send writes a second 'delivered' row that
    production never would. Both record paths (app + delivery.py)
    consult this before recording."""
    if not asset_id or not subscriber or not send_key:
        return False
    prior = find_prior_delivery(conn, asset_id, subscriber)
    return bool(prior and prior.get("send_key")
                and prior["send_key"] == send_key)


def find_alike_prior_delivery(conn, asset_id, subscriber,
                              threshold=ALIKE_JACCARD):
    """The strongest likeness between the candidate asset's text scan
    and any DIFFERENT asset already delivered to this subscriber.

    Returns (prior_delivery, alike_asset_id, similarity) for the best
    match at or over the threshold, else None. Only the recipient's
    own delivered set is compared — a handful of assets per customer —
    never the whole reservoir. A delivered asset carrying the SAME
    text_key as the candidate (the identical text under another asset
    record, e.g. a re-registered hero variant) counts as similarity
    1.0: same words, same letter, whatever the number says."""
    cand = get_asset(conn, asset_id)
    if not cand:
        return None
    cand_shingles = _shingles_from_blob(cand.get("text_shingles"))
    if not cand_shingles:
        return None
    rows = conn.execute(
        "SELECT DISTINCT asset_id FROM asset_activity"
        " WHERE subscriber = ? AND action = 'delivered' AND asset_id != ?",
        (subscriber, asset_id)).fetchall()
    best = None
    for row in rows:
        other_id = row[0]
        other = get_asset(conn, other_id)
        if not other:
            continue
        if cand.get("text_key") and other.get("text_key") == cand["text_key"]:
            sim = 1.0
        else:
            sim = shingle_jaccard(
                cand_shingles,
                _shingles_from_blob(other.get("text_shingles")))
        if sim >= threshold and (best is None or sim > best[2]):
            prior = find_prior_delivery(conn, other_id, subscriber)
            if prior:
                best = (prior, other_id, sim)
    return best


def duplicate_serve_check(conn, asset_id, subscriber, send_key=None,
                          actor="asset-gate"):
    """CC-1 + the likeness line (T360-3): refuse to SERVE the same
    letter twice to the SAME customer — the identical piece (CC-1),
    and, since James's 2026-12-10 02:02 ET ruling, any piece
    ALIKE_JACCARD (0.90) or more alike to one the customer already
    received: 90% alike or more IS the same letter.

    Returns None when the serve may proceed:
      - no prior 'delivered' row exists for (asset, subscriber), and
        nothing alike at/over the line was delivered to them either, or
      - the prior delivery carries the SAME logical-send key — an
        identical retry of a send already proven, which the provider's
        idempotency dedupe owns; refusing it would break the retry,
        not protect the customer.
    On a genuine repeat (a prior delivery under a different logical
    send), writes a 'refused_duplicate_customer' activity row naming
    the original delivery, commits, and returns the prior-delivery
    dict so the caller can log its own refusal row. On an alike hit,
    writes a 'refused_alike_customer' row naming the alike prior
    delivery and the similarity score, and returns that prior's dict
    extended with refusal_kind='alike', alike_asset_id and
    similarity."""
    if not asset_id or not subscriber:
        return None
    prior = find_prior_delivery(conn, asset_id, subscriber)
    if prior is not None:
        if send_key and prior["send_key"] and prior["send_key"] == send_key:
            return None
        _activity(
            conn, asset_id, "refused_duplicate_customer",
            detail=("repeat serve refused: already delivered to this customer"
                    " (activity %s at %s, delivery_log_id=%s)"
                    % (prior["activity_id"], prior["ts"],
                       prior["delivery_log_id"])),
            subscriber=subscriber,
            delivery_log_id=prior["delivery_log_id"], actor=actor)
        conn.commit()
        return prior
    alike = find_alike_prior_delivery(conn, asset_id, subscriber)
    if alike is not None:
        aprior, alike_asset_id, sim = alike
        _activity(
            conn, asset_id, "refused_alike_customer",
            detail=("alike serve refused: %.1f%% alike (shingle Jaccard %.4f)"
                    " to already-delivered %s (activity %s at %s,"
                    " delivery_log_id=%s) — %.0f%% alike or more is the"
                    " same letter (James's likeness line, 2026-12-10)"
                    % (sim * 100.0, sim, alike_asset_id,
                       aprior["activity_id"], aprior["ts"],
                       aprior["delivery_log_id"], ALIKE_JACCARD * 100.0)),
            subscriber=subscriber, counterparty=alike_asset_id,
            delivery_log_id=aprior["delivery_log_id"], actor=actor)
        conn.commit()
        out = dict(aprior)
        out["refusal_kind"] = "alike"
        out["alike_asset_id"] = alike_asset_id
        out["similarity"] = sim
        return out
    return None


# ---------------------------------------------------------------------
# Same-product clusters (T360-3 — James's likeness line, 2026-12-10):
# reservoir texts at/over ALIKE_JACCARD are marked in the registry as
# one product wearing different numbers. Marking only — no reservoir
# or registry row is ever deleted or merged by this section.
# ---------------------------------------------------------------------

def compute_text_clusters(conn, threshold=ALIKE_JACCARD):
    """Group the registry's distinct texts (by text_key) into
    same-product clusters at the likeness line. Two texts are linked
    when their stored shingle sets score >= threshold; a cluster is
    the connected component of those links (A alike B and B alike C
    clusters all three, even if A–C falls below the line — the chain
    is one product family). Cluster IDs (SLV-CLU-######) are assigned
    deterministically, ordered by each cluster's smallest text_key,
    and only to clusters of 2+ texts. Pure read; returns the stats
    dict mark_alike_clusters records."""
    ensure_tables(conn)
    scans = {}
    for text_key, blob in conn.execute(
            "SELECT text_key, text_shingles FROM asset_registry"
            " WHERE text_key IS NOT NULL").fetchall():
        if text_key not in scans or not scans[text_key]:
            scans[text_key] = _shingles_from_blob(blob)
    keys = sorted(scans)
    parent = {k: k for k in keys}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    pairs = 0
    for i, ka in enumerate(keys):
        sa = scans[ka]
        if not sa:
            continue
        for kb in keys[i + 1:]:
            sb = scans[kb]
            if not sb:
                continue
            if shingle_jaccard(sa, sb) >= threshold:
                pairs += 1
                ra, rb = find(ka), find(kb)
                if ra != rb:
                    parent[rb] = ra
    groups = {}
    for k in keys:
        groups.setdefault(find(k), []).append(k)
    clusters = [sorted(m) for m in groups.values() if len(m) >= 2]
    clusters.sort(key=lambda m: m[0])
    by_text = {}
    sizes = {}
    for n, members in enumerate(clusters, 1):
        cid = "SLV-CLU-%06d" % n
        sizes[cid] = len(members)
        for k in members:
            by_text[k] = cid
    return {"distinct_texts": len(keys), "pairs": pairs,
            "clustered_texts": len(by_text), "clusters": len(clusters),
            "clusters_by_text": by_text, "cluster_sizes": sizes,
            "threshold": threshold}


def mark_alike_clusters(conn, threshold=ALIKE_JACCARD):
    """Record the same-product clusters in asset_text_clusters. The
    table is a marking, not a ledger: each run recomputes wholesale
    and replaces the rows, stamped with the threshold applied and the
    time. Returns compute_text_clusters' stats."""
    stats = compute_text_clusters(conn, threshold=threshold)
    conn.execute("DELETE FROM asset_text_clusters")
    now = _now()
    for text_key, cid in stats["clusters_by_text"].items():
        conn.execute(
            "INSERT INTO asset_text_clusters"
            " (text_key, cluster_id, cluster_size, threshold, computed_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (text_key, cid, stats["cluster_sizes"][cid], threshold, now))
    conn.commit()
    return stats


def cluster_id_for_text(conn, text_key):
    """The same-product cluster a text belongs to, or None when the
    text stands alone at the current marking."""
    ensure_tables(conn)
    row = conn.execute(
        "SELECT cluster_id FROM asset_text_clusters WHERE text_key = ?",
        (text_key,)).fetchone()
    return row[0] if row else None


def record_intake(conn, source_ref, topic=None, text_html=None, image_ref=None,
                  source_kind="scraped-full-text", base_dir=None, actor="intake"):
    """Scan IN incoming material (scraped/fetched) under an intake ID —
    the inventory scan-in. Intake assets are never issuable."""
    return register_asset(conn, kind="intake", topic=topic, text_html=text_html,
                          image_ref=image_ref, source_kind=source_kind,
                          source_ref=source_ref, base_dir=base_dir, actor=actor)


# ---------------------------------------------------------------------
# The legal policy (scripts/legal_gate_check.py, as a real gate)
# ---------------------------------------------------------------------

_IMG_SRC_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.IGNORECASE)


def classify_image_ref(ref):
    """'house' (local static), 'unsplash', 'external' (anything else
    remote — the publisher class), or 'none'."""
    if not ref:
        return "none"
    r = str(ref).strip()
    if r.startswith(("http://", "https://")):
        if "images.unsplash.com" in r:
            return "unsplash"
        return "external"
    return "house"


def legal_policy_check(html_content, conn=None, source_kind=None):
    """The legal_gate_check.py policy, enforced locally (no network):
      - a publisher/external lead image is never displayed or
        rehosted: any <img> pointing at an external non-Unsplash host
        FAILS;
      - an Unsplash image is lawful only when the specific photo is
        on the rights record (when a registry connection is supplied);
      - a house image must be on the rights record when one is
        supplied (Q-983 manifest entries);
      - verbatim-republication stock (source_kind 'scraped-full-text'
        or 'publisher') FAILS — digest + attribute is the only
        lawful text mode; republication_safe is False by construction.
    Returns (ok: bool, reason: str)."""
    if source_kind in ("scraped-full-text", "publisher"):
        return (False, "REJECTED (legal policy): verbatim-republication stock "
                       "(source_kind=%s) — do not republish full text; digest "
                       "with attribution only. republication_safe=False." % source_kind)
    srcs = _IMG_SRC_RE.findall(html_content or "")
    for src in srcs:
        cls = classify_image_ref(src)
        if cls == "external":
            return (False, "REJECTED (legal policy): publisher/external lead "
                           "image %s — do not display or rehost a publisher "
                           "image; use a rights-manifested house image or a "
                           "recorded Unsplash photo." % src[:120])
        if conn is not None and cls == "unsplash":
            m = re.search(r"(photo-[0-9a-zA-Z\-]+)", src)
            pid = m.group(1) if m else None
            row = None
            if pid:
                row = conn.execute(
                    "SELECT ref_key FROM asset_rights WHERE ref_key = ?", (pid,)).fetchone()
            if not row:
                return (False, "REJECTED (legal policy): Unsplash photo %s is "
                               "not on the rights record — no rights without "
                               "a record." % (pid or src[:80]))
        if conn is not None and cls == "house":
            path = src.lstrip("/")
            row = conn.execute(
                "SELECT ref_key FROM asset_rights WHERE ref_key = ?", (path,)).fetchone()
            if not row:
                return (False, "REJECTED (legal policy): house image %s is "
                               "not on the rights record (Q-983 manifest)." % path)
    return (True, "legal policy pass (no publisher image; images on the rights record)")


# ---------------------------------------------------------------------
# Rights records
# ---------------------------------------------------------------------

def record_rights(conn, ref_key, kind, licence, basis, manifest_ref, actor="rights"):
    ensure_tables(conn)
    conn.execute(
        "INSERT INTO asset_rights (ref_key, kind, licence, basis, manifest_ref, recorded_at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(ref_key) DO UPDATE SET kind = excluded.kind,"
        " licence = excluded.licence, basis = excluded.basis,"
        " manifest_ref = excluded.manifest_ref, recorded_at = excluded.recorded_at",
        (ref_key, kind, licence, basis, manifest_ref, _now()))
    conn.commit()


def seed_rights_from_q983(conn, manifest_path):
    """Parse the Q-983 image licence manifest (.md tables) into
    asset_rights rows. Returns the number of entries recorded."""
    ensure_tables(conn)
    count = 0
    with open(manifest_path, "r", encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"\|\s*`(static/hero/[^`]+)`\s*\|", line)
            if not m:
                continue
            record_rights(
                conn, m.group(1), "house-image", "House-owned",
                "In-house media generation (house media pipeline); "
                "house-generated output = house-owned (Q-983 manifest)",
                "IMAGE-LICENSE-MANIFEST-2026-11-08.md (Q-983)")
            count += 1
    return count


SEED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "asset_rights_seed.json")


def seed_rights_from_seed_file(conn, seed_path=None):
    """Seed asset_rights from the shipped rights record
    (asset_rights_seed.json — RIGHTS-MANIFEST-2026-12-08: the deployed
    GLOBAL_IMAGE_MAP pool + the barred publisher class). This is the
    ONE loader for that file: scripts/backfill_asset_registry.py runs
    it as the deploy precondition, and app.py's boot convergence runs
    it whenever the table is empty — a fresh-boot book (Render) can
    never be reached by the local backfill, so without the boot leg
    the precondition could never execute there and the asset gate
    refused every photographed letter (refused_asset_gate,
    2026-12-11). Idempotent by ref_key (record_rights upserts).
    Raises on a missing/malformed seed file: a caller that must not
    fail (boot) catches and logs, and the gate stays fail-closed on
    the empty record. Returns the number of entries recorded."""
    seed_path = seed_path or SEED_FILE
    with open(seed_path, encoding="utf-8") as fh:
        seed = json.load(fh)
    count = 0
    for entry in seed.get("rights", []) + seed.get("barred", []):
        record_rights(conn, entry["ref_key"], entry["kind"], entry["licence"],
                      entry["basis"], entry["manifest_ref"],
                      actor="rights-seed")
        count += 1
    return count


# ---------------------------------------------------------------------
# Registry census
# ---------------------------------------------------------------------

def census(conn):
    ensure_tables(conn)
    out = {}
    for status, n in conn.execute(
            "SELECT status, COUNT(*) FROM asset_registry GROUP BY status").fetchall():
        out[status] = n
    out["distinct_texts"] = conn.execute(
        "SELECT COUNT(DISTINCT text_key) FROM asset_registry WHERE text_key IS NOT NULL"
    ).fetchone()[0]
    out["total_assets"] = conn.execute("SELECT COUNT(*) FROM asset_registry").fetchone()[0]
    out["rights_records"] = conn.execute("SELECT COUNT(*) FROM asset_rights").fetchone()[0]
    out["activity_rows"] = conn.execute("SELECT COUNT(*) FROM asset_activity").fetchone()[0]
    return out
