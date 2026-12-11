"""Customer-surface hygiene — Customer-Journey Fix Wave (2026-12-10).

One implementation for the rules every customer-visible surface obeys,
written after the Dec 10 outside test walked the live site as a
customer and found 9 defects (CUSTOMER-JOURNEY-TEST-2026-12-10.md):

1. No unfilled template placeholder ("{article_id}", "{{ engine_version }}")
   and no internal build marker (engine version strings, phase codes)
   may ever reach a customer's eyes. SEND paths refuse on a hit
   (delivery_agent_send in app.py and in delivery.py); READ paths
   (the VIP portal) scrub instead — the material there was already
   delivered, so the read must not re-print the defect.
2. Every email carries a working one-click unsubscribe link in the
   BODY — the promise /sales, the FAQ and the email's own footer all
   make. A List-Unsubscribe header alone did not discharge it: the
   trial email the test received carried no link at all.
3. The language entrance serves exactly the languages the reservoir
   actually stocks (en / es / pt-BR) — the maze's real cells, per
   the reservoir census. Anything else normalises to English rather
   than pretending to be served.

Stdlib only — safe for every beat copy and for tests.
"""
import base64
import hashlib
import hmac
import re

SERVED_LANGUAGES = ('en', 'es', 'pt-BR')

_PLACEHOLDER_PATTERNS = (
    re.compile(r'\{\{[^}]{0,80}\}\}'),
    re.compile(r'\{[a-z][a-z0-9_]{2,}\}'),
)

_INTERNAL_MARKERS = (
    'INTERNAL_WORKER',
    'CONTROLLED_RETRY',
    'HYDRAMETRIC',
    'PHASE3.1',
    'PHASE2_ALL_COMPLETE',
    'A++-INTEL',
    'Engine: v3',
)


def guard_reason(subject, html, extra_markers=()):
    """Return a refusal reason when a customer-bound subject/body
    carries an unfilled placeholder or an internal build marker,
    else None. extra_markers lets the caller add its own exact
    internal strings (the live engine-version / audit-stamp values).
    """
    text = f"{subject or ''}\n{html or ''}"
    for pat in _PLACEHOLDER_PATTERNS:
        m = pat.search(text)
        if m:
            return (f'unfilled placeholder on customer surface: '
                    f'{m.group(0)[:60]}')
    for marker in tuple(extra_markers) + _INTERNAL_MARKERS:
        if marker and marker in text:
            return (f'internal build marker on customer surface: '
                    f'{str(marker)[:60]}')
    return None


def scrub(html, extra_markers=()):
    """Remove placeholders and internal markers from already-built
    customer HTML (read paths). Send paths must use guard_reason and
    refuse instead — a scrubbed send would hide a broken build."""
    if not html:
        return html
    out = str(html)
    for pat in _PLACEHOLDER_PATTERNS:
        out = pat.sub('', out)
    for marker in tuple(extra_markers) + _INTERNAL_MARKERS:
        out = out.replace(str(marker), '')
    return out


def unsub_token(email, secret):
    """The signed one-click unsubscribe token — the identical shape
    app.py's _unsub_token mints (payload|sig, HMAC-SHA256, 32 hex),
    so links minted on either send path verify at /unsubscribe."""
    payload = f"unsub|{(email or '').strip().lower()}"
    sig = hmac.new(secret.encode('utf-8'), payload.encode('utf-8'),
                   hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(
        f"{payload}|{sig}".encode('utf-8')).decode('utf-8')


_UNSUB_COPY = {
    'en': ('Unsubscribe',
           'One click stops this mail — immediately, no questions, '
           'no retention maze.'),
    'es': ('Cancelar la suscripción',
           'Un clic detiene este correo — de inmediato, sin '
           'preguntas y sin trabas.'),
    'pt-BR': ('Cancelar a assinatura',
              'Um clique interrompe este e-mail — imediatamente, sem '
              'perguntas e sem obstáculos.'),
}


def unsubscribe_url(email, secret, base_url='https://silvius.world'):
    return (f"{str(base_url).rstrip('/')}/unsubscribe"
            f"?token={unsub_token(email, secret)}")


def unsubscribe_block(email, secret, base_url='https://silvius.world',
                      language='en'):
    """The footer block every send carries: the promise, in the
    subscriber's language, with the signed link."""
    label, line = _UNSUB_COPY.get(language, _UNSUB_COPY['en'])
    url = unsubscribe_url(email, secret, base_url)
    return (
        '<div style="margin-top:28px;padding:16px 20px;'
        'background:#0a0f1e;border-top:1px solid #1e293b;'
        'text-align:center;font-size:12px;color:#94a3b8;'
        'line-height:1.6;">'
        f'{line}<br>'
        f'<a href="{url}" style="color:#38bdf8;'
        f'text-decoration:underline;">{label}</a>'
        '</div>')


def inject_unsubscribe(html, email, secret,
                       base_url='https://silvius.world',
                       language='en'):
    """Insert the unsubscribe block before </body> (or append it).
    Idempotent: an email already carrying a signed unsubscribe link
    is left untouched."""
    if not html:
        return html
    if '/unsubscribe?token=' in html:
        return html
    block = unsubscribe_block(email, secret, base_url, language)
    idx = html.lower().rfind('</body>')
    if idx != -1:
        return html[:idx] + block + html[idx:]
    return html + block


def normalize_language(value):
    """Map a signup's language value onto a served maze language.
    Unknown or absent values become English — the entrance never
    claims a language the reservoir does not stock."""
    v = str(value or '').strip().lower().replace('_', '-')
    if v in ('es', 'es-es', 'es-mx', 'es-419', 'spanish', 'espanol',
             'español'):
        return 'es'
    if v in ('pt', 'pt-br', 'pt-pt', 'portuguese', 'portugues',
             'português'):
        return 'pt-BR'
    return 'en'
