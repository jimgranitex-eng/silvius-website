"""SUPPORT FLEET — sector-split support email for Silvius (lab build).

James's order, Tue 2026-12-08 16:46 ET: stand up the free design from the
house counter-proposal (COUNTER-PROPOSAL-EMAIL-FLEET-2026-12-08) and split
support into SECTORS on the house domain. Each sector is an isolated queue
with its own numbering prefix and its own seat pool drawn from Hydra's
400-seat planetary roster (MSG-2026-12-08-07: 40 languages x 10 seats).
A ticket never mixes categories; a misrouted ticket is RE-FILED into the
right queue (new number in that queue, old number kept on the thread),
never answered cross-queue.

This module is configuration + pure routing logic only. The ticket store
stays the lab's existing support_tickets / support_ticket_messages
tables; app.py owns all database work and calls in here for:

  * SECTOR_ADDRESSES  — address -> queue intake mapping
  * normalize_category — any raw category/address -> (queue, escalation)
  * seat_for           — (queue, language, escalation) -> roster seat
  * ref formatting     — per-queue SIL-prefixed numbering

Queues (James's four categories, 2026-12-08):
  billing           payments, charges, card problems
  customer_service  general member help (support@ is the general door)
  technical         can't open the email, can't sign in, access/delivery
  signup            signing up, trial questions, onboarding problems

Escalation classes (orthogonal to queue, set at intake or triage):
  refund  -> Owner's Refund Queue (#SIL-REF-*). James clicks; no AI
             performs refunds (James's standing law, 2026-12-07 17:03).
  legal   -> James (#SIL-LEG-* view) via the Vault & Legal seat.

Seat pools come from Hydra's roster structure (seat_id = <LANG>-NN,
function fixed by seat number on every language desk):
  01/02 Delivery & Onboarding (SIL-DEL) · 03/04 Billing & Dispute Prep
  (SIL-DSP) · 05/06 Refund Queue Prep (SIL-REF) · 07/08 Retention &
  Preferences (SIL-HND) · 09 Switchboard / Voice Triage (SIL-GEN) ·
  10 Vault & Legal Escalation (SIL-LEG).
Hydra's roster assigns FUNCTIONS, not sectors; the queue->pool mapping
below is the HOUSE routing rule built on those functions, recorded as
house-defined in EMAIL-FLEET-STANDUP-2026-12-08.md.

Triage is DRAFT-ONLY: replies are written through the existing
reply-draft endpoint, which never sends by design. Nothing in this
module sends mail.
"""

import re

DOMAIN = 'silvius.world'

QUEUES = ('billing', 'customer_service', 'technical', 'signup')

# Per-queue ticket-number prefixes. Refund-class and legal-class items
# carry their own series so James's two queues read at a glance.
QUEUE_PREFIX = {
    'billing': 'BIL',
    'customer_service': 'CS',
    'technical': 'TEC',
    'signup': 'SGN',
}
ESCALATION_PREFIX = {'refund': 'REF', 'legal': 'LEG'}

# Sector addresses on the house domain -> queue. support@ stays the
# general door (customer_service). Any other address on the domain
# (admin@, briefings@, a typo'd local part) defaults to the general
# door rather than being lost — the desk re-files from there.
SECTOR_ADDRESSES = {
    'billing': 'billing',
    'support': 'customer_service',
    'help': 'customer_service',
    'tech': 'technical',
    'technical': 'technical',
    'signup': 'signup',
    'signups': 'signup',
    'join': 'signup',
}

# Raw category (form selector, admin API, legacy values) ->
# (queue, escalation). Legacy lab values map onto James's four queues:
# 'delivery' and access problems are technical in his taxonomy;
# 'account' (plan/pause/cancel) is customer service.
CATEGORY_MAP = {
    'billing': ('billing', None),
    'refund': ('billing', 'refund'),
    'chargeback': ('billing', 'refund'),
    'dispute': ('billing', None),
    'technical': ('technical', None),
    'tech': ('technical', None),
    'delivery': ('technical', None),
    'access': ('technical', None),
    'signup': ('signup', None),
    'signups': ('signup', None),
    'trial': ('signup', None),
    'onboarding': ('signup', None),
    'customer_service': ('customer_service', None),
    'support': ('customer_service', None),
    'general': ('customer_service', None),
    'account': ('customer_service', None),
    'other': ('customer_service', None),
    'legal': ('customer_service', 'legal'),
}

# Queue -> roster seat pool (seat numbers on every language desk).
# A = primary, B = overflow (the desk applies Hydra's 10% daily-share
# cap when moving a ticket from A to B; intake assigns A).
SEAT_POOLS = {
    'billing': ('SIL-DSP', (3, 4)),
    'customer_service': ('SIL-HND', (7, 8)),
    'technical': ('SIL-DEL', (1, 2)),
    'signup': ('SIL-DEL', (1, 2)),
}
REFUND_POOL = ('SIL-REF', (5, 6))
LEGAL_SEAT = ('SIL-LEG', (10,))
GENERAL_SEAT = ('SIL-GEN', (9,))  # switchboard / voice triage overflow

# The 40 roster languages (MSG-07; geofence-clean: RU/CN/EG excluded).
LANGUAGES = (
    'en', 'es', 'fr', 'de', 'pt', 'it', 'nl', 'sv', 'no', 'da', 'fi',
    'pl', 'cs', 'ro', 'hu', 'el', 'tr', 'ja', 'ko', 'zh-TW', 'ar',
    'he', 'hi', 'bn', 'th', 'vi', 'id', 'ms', 'tl', 'uk', 'sr', 'hr',
    'sk', 'bg', 'lt', 'lv', 'et', 'sl', 'is', 'sw',
)

_REFUND_RE = re.compile(r'\brefund', re.IGNORECASE)
_LEGAL_RE = re.compile(
    r'\b(gdpr|erasure|delete my data|lawyer|attorney|lawsuit|legal|'
    r'court|subpoena|privacy request)\b', re.IGNORECASE)


def queue_for_address(address):
    """Sector intake: the To: address picks the queue. Unknown local
    parts on the house domain fall to the general door, never to /dev/null."""
    if not address:
        return 'customer_service'
    local = str(address).strip().lower().split('@')[0].split('+')[0]
    return SECTOR_ADDRESSES.get(local, 'customer_service')


_GENERIC_CATEGORIES = ('', 'other', 'general')


def normalize_category(raw_category=None, to_address=None, subject='', body=''):
    """Resolve any intake signal to (queue, escalation).

    Priority: a specific raw category (the form's selector, the admin
    API) names the queue; a generic/absent category defers to the To:
    address's sector. Either way, a refund signal in the text makes
    the ticket refund-class wherever it lands — it belongs to the
    Owner's Refund Queue (and a refund ask sitting in the general
    door is re-homed to billing, where its queue lives).
    """
    text = f'{subject or ""}\n{body or ""}'
    raw = str(raw_category).strip().lower() if raw_category else ''
    queue = escalation = None
    if raw and raw not in _GENERIC_CATEGORIES and raw in CATEGORY_MAP:
        queue, escalation = CATEGORY_MAP[raw]
    if queue is None:
        queue = queue_for_address(to_address) if to_address else 'customer_service'
    if escalation is None:
        if _REFUND_RE.search(text):
            escalation = 'refund'
            if queue == 'customer_service':
                queue = 'billing'
        elif _LEGAL_RE.search(text):
            escalation = 'legal'
    return queue, escalation


def seat_for(queue, language='en', escalation=None):
    """The roster seat a new ticket is assigned to: (seat_id, pool).

    Refund-class -> Refund Queue Prep A seat; legal-class -> Vault &
    Legal Escalation seat; otherwise the queue pool's A seat on the
    ticket's language desk. Unknown languages fall back to English.
    """
    lang = (language or 'en').strip()
    if lang not in LANGUAGES:
        lang = 'en'
    code = lang.upper()
    if escalation == 'refund':
        pool, numbers = REFUND_POOL
    elif escalation == 'legal':
        pool, numbers = LEGAL_SEAT
    else:
        pool, numbers = SEAT_POOLS.get(queue, SEAT_POOLS['customer_service'])
    return f'{code}-{numbers[0]:02d}', pool


def counter_key(queue, escalation=None):
    """The numbering series a ticket draws from: its escalation series
    if it carries one, else its queue's series."""
    if escalation in ESCALATION_PREFIX:
        return ESCALATION_PREFIX[escalation]
    return QUEUE_PREFIX.get(queue, 'CS')


def format_ref(prefix, seq):
    return f'#SIL-{prefix}-{int(seq):04d}'


# --- Draft reply templates (triage desks use these via the existing
# reply-draft endpoint; drafts only — they never send from here).
# Every template carries the AI disclosure line (James's standing
# JUST-DO-IT disclosure ruling, 2026-12-07 16:40 ET).
AI_DISCLOSURE = (
    'You are writing with an AI support assistant from Silvius World; '
    'a person reviews every reply before it is sent, and you can ask '
    'for a person at any time.')

DRAFT_TEMPLATES = {
    'billing': (
        'Hello — thank you for writing to the Silvius billing desk. '
        'We are reading your subscription record and will answer from '
        'it directly. ' + AI_DISCLOSURE),
    'refund': (
        'Hello — your refund request is in our founder\'s billing '
        'queue for review; refunds are decided there personally, '
        'never by automation. Your ticket number is on this thread — '
        'keep it with your records. ' + AI_DISCLOSURE),
    'customer_service': (
        'Hello — thank you for writing to Silvius support. We have '
        'your message and will answer here on this thread. '
        + AI_DISCLOSURE),
    'technical': (
        'Hello — thank you for writing to Silvius technical support. '
        'Let\'s get your email opening properly: first check your '
        'spam/promotions folder, then tell us on this thread which '
        'mail app you read with, and we will walk it through with '
        'you. ' + AI_DISCLOSURE),
    'signup': (
        'Hello — thank you for your interest in Silvius. We will '
        'walk you through joining step by step on this thread. '
        + AI_DISCLOSURE),
    'legal': (
        'Hello — we acknowledge your message and have placed it in '
        'the legal escalation queue for review. We make no promises '
        'in this reply; the review itself is the next step. '
        + AI_DISCLOSURE),
}
