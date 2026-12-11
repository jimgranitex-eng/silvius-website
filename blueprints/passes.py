"""
Blueprint: passes — the one-time pass doors (James's approval,
2026-12-10 22:30 ET; spec: ONE-TIME-PASS-STUDY-2026-12-10.md +
PASS-EXCHANGE-DOSSIER-2026-12-10.md; engine: passes.py).

Routes:
  GET  /pass/<kind>      the agreement page — Study 1 Part 3's text
                         with the regional variants; the tick is
                         captured BEFORE money moves (it is the
                         EU/UK consent mechanism, the Visa 5.4.2.5
                         disclosure record, and Quebec's express
                         opportunity to accept or decline).
  POST /pass/checkout    records the ticked intent (passes.py) and
                         302s to James's Square payment link. The
                         link URLs live in env (SQUARE_PASS_*_LINK)
                         — staff never operate Square; until a link
                         is configured the door is inert and the page
                         says so plainly.
  GET  /pass/<kind>/jp   convenience alias for ?region=JP.

Japan: region JP renders the built ASCT variant with the door
DARK — no form, no checkout (checkout refuses JP outright).

Register: app.register_blueprint(passes_bp)
"""
import os

from flask import Blueprint, request, redirect, abort, Response

passes_bp = Blueprint("passes", __name__)

_PAGE = """<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — Silvius</title>
<style>
  body{{margin:0;background:#0b0f19;color:#e2e8f0;font-family:Arial,sans-serif;}}
  .wrap{{max-width:640px;margin:0 auto;padding:28px 20px 40px;}}
  h1{{font-size:22px;color:#f59e0b;line-height:1.3;}}
  p{{font-size:15px;line-height:1.65;}}
  .price-line{{font-size:17px;}}
  .tickbox{{background:#0f172a;border:1px solid #d97706;border-radius:10px;padding:16px 18px;margin:20px 0;}}
  .tickbox label{{display:flex;gap:10px;align-items:flex-start;cursor:pointer;font-size:15px;line-height:1.55;}}
  .tickbox input{{margin-top:4px;transform:scale(1.25);}}
  .disc{{background:#0f172a;border:1px solid #1e293b;border-radius:10px;padding:14px 18px;font-size:13.5px;color:#a8c6e0;}}
  label.email{{display:block;margin:18px 0 6px;font-size:14px;color:#a8c6e0;}}
  input[type=email]{{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#e2e8f0;font-size:15px;}}
  .btn{{display:inline-block;background:#d97706;color:#fff;padding:14px 22px;text-decoration:none;font-weight:bold;border-radius:8px;border:0;font-size:16px;cursor:pointer;width:100%;margin-top:16px;}}
  .err{{background:#3f1d1d;border:1px solid #b91c1c;color:#fecaca;border-radius:8px;padding:12px 16px;}}
  .soon{{background:#0f172a;border:1px solid #1e293b;border-radius:10px;padding:16px 18px;color:#a8c6e0;}}
  footer{{margin-top:34px;font-size:12px;color:#64748b;line-height:1.6;}}
  a{{color:#fbbf24;}}
</style>
</head>
<body>
<div class="wrap">
  <p style="font-size:11px;text-transform:uppercase;letter-spacing:3px;color:#fbbf24;font-weight:bold;">Silvius World</p>
  <h1>{heading}</h1>
  {error}
  {body}
  {form}
  <footer>
    <p>Silvius Editorial / J. Farland — Silvius World</p>
    <p>{postal}</p>
    <p>Silvius briefings are curated and produced with AI systems, published under the Farland editorial name. We say so plainly, on the page — nothing about that is hidden.</p>
    <p>Refunds, in plain words: if you ask for a refund, we refund in full, at once, any time within 3 months of the end of your last service, paid from our refund reserve through Square — every refund request is approved by the owner personally. One condition: a customer who takes a refund is closed to further service. Full terms: <a href="/terms">silvius.world/terms</a>.</p>
  </footer>
</div>
</body>
</html>"""


def _region():
    r = (request.args.get('region')
         or request.form.get('region') or 'US').strip().upper()
    return r or 'US'


def _attribution_from(req):
    keys = ('utm_source', 'utm_medium', 'utm_campaign', 'ref', 'lane')
    out = {}
    for k in keys:
        v = req.values.get(k)
        if v:
            out[k] = v
    return out


@passes_bp.route('/pass/<kind>', methods=['GET'])
def pass_page(kind):
    import passes as _passes
    p = _passes.product(kind)
    if not p or not p['enabled']:
        abort(404)
    region = _region()
    copy = _passes.agreement_copy(kind, region)
    error = ''
    if request.args.get('error') == 'tick':
        error = ('<div class="err">Please tick the box first — the'
                 ' agreement has to be accepted before payment.</div>')
    elif request.args.get('error') == 'email':
        error = ('<div class="err">Please enter the email the pass'
                 ' should be delivered to.</div>')

    body = ''.join(f'<p>{para}</p>' for para in copy['paragraphs'])
    if copy['disclosure']:
        body += f'<div class="disc">{copy["disclosure"]}</div>'

    form = ''
    if copy['dark']:
        form = ('<div class="soon">Passes are not on sale in Japan'
                ' yet.</div>')
    elif not _passes.door_open(kind):
        form = ('<div class="soon"><strong>Opening soon.</strong>'
                ' This pass is not on sale yet — the payment door is'
                ' being finished. Nothing can be charged from this'
                ' page today.</div>')
    else:
        hidden = ''.join(
            f'<input type="hidden" name="{k}" value="{v}">'
            for k, v in _attribution_from(request).items())
        form = f"""
  <form method="post" action="/pass/checkout">
    <input type="hidden" name="kind" value="{kind}">
    <input type="hidden" name="region" value="{region}">
    {hidden}
    <div class="tickbox">
      <label><input type="checkbox" name="agree" value="yes" required>
      <span>{copy['tick']}</span></label>
    </div>
    <label class="email" for="p-email">Email for delivery</label>
    <input type="email" id="p-email" name="email" required autocomplete="email" placeholder="you@example.com">
    <button type="submit" class="btn">Continue to payment — ${p['price']:.2f} once</button>
  </form>"""
    html = _PAGE.format(
        lang=copy['lang'], title=f"{p['tier']} Pass",
        heading=copy['title'], error=error, body=body, form=form,
        postal=(os.environ.get('FOOTER_POSTAL_ADDRESS') or ''))
    return Response(html, mimetype='text/html')


@passes_bp.route('/pass/checkout', methods=['POST'])
def pass_checkout():
    import passes as _passes
    from db import get_connection
    kind = (request.form.get('kind') or '').strip().lower()
    p = _passes.product(kind)
    if not p or not p['enabled']:
        abort(404)
    region = _region()
    # Japan's door is dark — built, never sold (see passes.py).
    if region == 'JP':
        return Response(
            'Passes are not sold in Japan at this time.', status=403,
            mimetype='text/plain')
    email = (request.form.get('email') or '').strip().lower()
    if not email or '@' not in email:
        return redirect(f'/pass/{kind}?region={region}&error=email')
    if request.form.get('agree') != 'yes':
        # Fail-closed: no tick, no checkout — the tick IS the consent
        # mechanism (Study 1, Part 3).
        return redirect(f'/pass/{kind}?region={region}&error=tick')
    link = _passes.link_for(kind)
    if not link:
        return redirect(f'/pass/{kind}?region={region}')
    attribution = _attribution_from(request)
    attribution['landing_page'] = f'/pass/{kind}'
    conn = get_connection()
    try:
        _passes.record_intent(conn, email, kind, region=region,
                              attribution=attribution)
    finally:
        conn.close()
    return redirect(link, code=302)
