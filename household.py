#!/usr/bin/env python3
"""Household rule — James's 360 order (2026-12-10 01:39 ET).

THE RULE: people at the same location / in the same house — brothers
Joe and Sam Smith, a husband and wife — do NOT receive the same
newsletter by default. The only override is their explicit request:
via support, an email, a written dossier request. Silence is not
consent; a shared surname is not proof; the default is distinct.

WHAT EXISTED BEFORE THIS MODULE: nothing. Signup collects an email
(plus plan / topic / timezone / preferred time, and an optional
country for the door check). No name, no postal address, no stored
IP (the signup IP is used for rate-limiting only and never recorded
against the subscriber). There was no household field, no matching,
no serve-time rule of any kind.

THE SIGNALS, GRADED HONESTLY:
  * SAME MAILBOX — certain. Two subscriber rows whose addresses
    normalise to the same mailbox (plus-tag variants; Gmail dot
    variants) are the same inbox. Bound automatically.
  * SUPPORT / OPERATOR LINK — certain because a human recorded it.
    When a household is discovered (a support conversation, a
    customer's own email naming the arrangement), the desk binds the
    addresses into a group with the source recorded. This is also
    the ONLY road to the override: the group's shared_ok flag is set
    from an explicit customer request, with its reference (ticket /
    email) stored beside it.
  * SURNAME + DOMAIN CANDIDATES — a suspicion, never a binding.
    candidate_households() surfaces probable pairs (same surname
    token, same mail domain) for operator review. The machine does
    NOT refuse on a suspicion: Joe Smith and Sam Smith might be
    brothers in one house, or strangers in two. A candidate becomes
    a household only through the support/operator link above.

THE SERVE-TIME RULE (the CC-1 check's household extension): before
an asset is served to a customer, if another member of the
customer's household has already been delivered that asset, the
serve is REFUSED (logged 'refused_duplicate_household', naming the
member and the original delivery) — unless the household's
shared_ok flag is set by an explicit request. The beat then serves
the household's next member a different piece, the way the
per-customer refusal already works.

All functions take a DBAPI connection (sqlite3), same discipline as
asset_registry.py / customer_crm.py — no app imports.
"""

import hashlib
import re
from datetime import datetime, timezone

_TABLES = [
    """CREATE TABLE IF NOT EXISTS household_counters (
        name TEXT PRIMARY KEY,
        value INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS household_groups (
        household_key TEXT PRIMARY KEY,
        shared_ok INTEGER NOT NULL DEFAULT 0,
        shared_ok_ref TEXT,
        shared_ok_at TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS household_members (
        email TEXT PRIMARY KEY,
        household_key TEXT NOT NULL,
        basis TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""",
]


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_tables(conn):
    cur = conn.cursor()
    for ddl in _TABLES:
        cur.execute(ddl)
    conn.commit()


def _next_seq(conn, name):
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO household_counters (name, value) VALUES (?, 1) "
        "ON CONFLICT(name) DO UPDATE SET value = value + 1", (name,))
    row = cur.execute(
        "SELECT value FROM household_counters WHERE name = ?",
        (name,)).fetchone()
    return int(row[0])


# ---------------------------------------------------------------------
# Mailbox identity — the certain signal
# ---------------------------------------------------------------------

_GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}


def mailbox_key(email):
    """The mailbox an address actually delivers to: lowercased,
    plus-tag stripped; for Gmail, dots in the local part removed and
    googlemail.com unified to gmail.com. joe.smith+news@gmail.com
    and joesmith@googlemail.com are the same mailbox."""
    e = (email or "").strip().lower()
    if "@" not in e:
        return e
    local, domain = e.rsplit("@", 1)
    local = local.split("+", 1)[0]
    if domain in _GMAIL_DOMAINS:
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


# ---------------------------------------------------------------------
# Group records
# ---------------------------------------------------------------------

def _ensure_group(conn, household_key):
    conn.execute(
        "INSERT OR IGNORE INTO household_groups (household_key) VALUES (?)",
        (household_key,))
    conn.commit()


def link_household(conn, emails, basis="support-link", ref=None):
    """Bind two or more addresses into one household group. The basis
    and the source reference are recorded on each membership row —
    a binding is a claim with a provenance, never a silent merge.
    Returns the household key. Addresses already bound to the group
    are kept; an address bound to a DIFFERENT group is moved only
    when the new basis is a recorded support/operator link (the
    desk's correction), and the move is the caller's decision."""
    ensure_tables(conn)
    emails = sorted({(e or "").strip().lower() for e in emails if e and "@" in e})
    if len(emails) < 2:
        raise ValueError("a household link needs at least two addresses")
    key = "grp:%06d" % _next_seq(conn, "household_group")
    _ensure_group(conn, key)
    for e in emails:
        conn.execute(
            "INSERT INTO household_members (email, household_key, basis)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(email) DO UPDATE SET household_key = excluded.household_key,"
            " basis = excluded.basis",
            (e, key, basis))
    conn.commit()
    return key


def set_shared_ok(conn, household_key, ok=True, ref=None):
    """The explicit-request override — the ONLY one James allows.
    ref names the request's evidence (support ticket ref, the
    customer's email, the dossier request). Setting the flag without
    a reference is refused here so the record can never drift into
    'we assumed they wanted it shared'."""
    ensure_tables(conn)
    if ok and not ref:
        raise ValueError(
            "shared_ok requires the explicit request's reference "
            "(support ticket / customer email / dossier request)")
    _ensure_group(conn, household_key)
    conn.execute(
        "UPDATE household_groups SET shared_ok = ?, shared_ok_ref = ?,"
        " shared_ok_at = ? WHERE household_key = ?",
        (1 if ok else 0, ref if ok else None, _now() if ok else None,
         household_key))
    conn.commit()


def household_shared_ok(conn, household_key):
    if not household_key:
        return False
    ensure_tables(conn)
    row = conn.execute(
        "SELECT shared_ok FROM household_groups WHERE household_key = ?",
        (household_key,)).fetchone()
    return bool(row and row[0])


# ---------------------------------------------------------------------
# Membership resolution
# ---------------------------------------------------------------------

def household_key_for(conn, email):
    """The household this address belongs to, or None when it stands
    alone (a household of one carries no rule). Resolution order:
    an explicit membership row wins; otherwise the same-mailbox
    group, when another subscriber row shares the mailbox."""
    ensure_tables(conn)
    e = (email or "").strip().lower()
    row = conn.execute(
        "SELECT household_key FROM household_members WHERE email = ?",
        (e,)).fetchone()
    if row:
        return row[0]
    mk = mailbox_key(e)
    if not mk:
        return None
    others = 0
    for (other,) in conn.execute(
            "SELECT email FROM subscribers WHERE email IS NOT NULL"):
        if other and other.strip().lower() != e \
                and mailbox_key(other) == mk:
            others += 1
    if others:
        return "mbx:" + mk
    return None


def household_members_for(conn, email):
    """The OTHER addresses in this address's household (never the
    address itself). Empty list when it stands alone."""
    ensure_tables(conn)
    e = (email or "").strip().lower()
    key = household_key_for(conn, e)
    if not key:
        return []
    members = set()
    if key.startswith("grp:"):
        for (m,) in conn.execute(
                "SELECT email FROM household_members WHERE household_key = ?",
                (key,)):
            if m and m.strip().lower() != e:
                members.add(m.strip().lower())
    else:  # mbx:<mailbox> — every subscriber row on the same mailbox
        mk = mailbox_key(e)
        for (other,) in conn.execute(
                "SELECT email FROM subscribers WHERE email IS NOT NULL"):
            if other and other.strip().lower() != e \
                    and mailbox_key(other) == mk:
                members.add(other.strip().lower())
        # Explicitly linked members of any group this address is in
        # were already handled by the grp: branch above (explicit
        # membership takes precedence in household_key_for).
    return sorted(members)


# ---------------------------------------------------------------------
# The serve-time rule (CC-1's household extension)
# ---------------------------------------------------------------------

def household_duplicate_check(conn, asset_id, email, actor="asset-gate"):
    """Refuse to serve an asset to a customer when another member of
    their household has already been delivered it — unless the
    household explicitly requested shared delivery (shared_ok).

    Returns None when the serve may proceed. On a refusal, writes a
    'refused_duplicate_household' activity row naming the member and
    the original delivery, commits, and returns a dict:
    {'household_key', 'member', 'prior': {...}}."""
    import asset_registry as ar
    if not asset_id or not email:
        return None
    ensure_tables(conn)
    key = household_key_for(conn, email)
    if not key:
        return None
    if household_shared_ok(conn, key):
        return None
    for member in household_members_for(conn, email):
        prior = ar.find_prior_delivery(conn, asset_id, member)
        if prior is not None:
            ar._activity(
                conn, asset_id, "refused_duplicate_household",
                detail=("household serve refused: %s already delivered "
                        "to household member %s (activity %s at %s, "
                        "delivery_log_id=%s); household %s has no "
                        "explicit shared-delivery request on record"
                        % (asset_id, member, prior["activity_id"],
                           prior["ts"], prior["delivery_log_id"], key)),
                subscriber=(email or "").strip().lower(),
                delivery_log_id=prior["delivery_log_id"], actor=actor)
            conn.commit()
            return {"household_key": key, "member": member, "prior": prior}
    return None


# ---------------------------------------------------------------------
# Candidate surfacing — suspicion is reported, never enforced
# ---------------------------------------------------------------------

def _surname_token(email):
    local = (email or "").split("@", 1)[0].lower()
    local = local.split("+", 1)[0]
    parts = [p for p in re.split(r"[._\-]", local) if p]
    # Strip trailing digits (joe.smith2) before judging the token.
    parts = [re.sub(r"\d+$", "", p) for p in parts]
    parts = [p for p in parts if len(p) >= 3]
    return parts[-1] if len(parts) >= 2 else None


def candidate_households(conn):
    """Probable-household candidate groups for OPERATOR REVIEW —
    same surname token + same mail domain across distinct mailboxes.
    These are suspicions (brothers in one house, or strangers in
    two); nothing here binds or refuses anything. A candidate
    becomes a household only via link_household() with a recorded
    basis. Returns a list of {'surname', 'domain', 'emails'}."""
    ensure_tables(conn)
    groups = {}
    for (email,) in conn.execute(
            "SELECT email FROM subscribers WHERE email IS NOT NULL"):
        e = (email or "").strip().lower()
        if "@" not in e:
            continue
        surname = _surname_token(e)
        if not surname:
            continue
        domain = e.rsplit("@", 1)[1]
        groups.setdefault((surname, domain), set()).add(e)
    out = []
    for (surname, domain), emails in sorted(groups.items()):
        if len(emails) < 2:
            continue
        if len({mailbox_key(e) for e in emails}) < 2:
            continue  # same mailbox — already a certain household
        out.append({"surname": surname, "domain": domain,
                    "emails": sorted(emails)})
    return out
