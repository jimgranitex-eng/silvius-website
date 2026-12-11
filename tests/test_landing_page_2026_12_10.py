"""Sales landing page (2026-12-10) — James's order: "a landing
sales page for sales and traffic management."

Covers: the /sales route serves 200 with copy that matches the
verified live product (prices, cadence, LRH refund form, Farland
signature, postal footer), no dead internal links, the existing
Square checkout doors, and — the traffic-management point — the
arrival attribution (utm/ref/lane) persisting into the signup's
customer_events record through the existing /start-trial flow.

Isolation style, same as the wave suites: env is set BEFORE the app
import; every test runs against this file's own temp book; the
Resend key is popped so no real mail can leave.
"""
import os
import re
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='landing-tests-')
_DB = os.path.join(_TMP, 'landing.db')
os.environ['SILVIUS_DB_PATH'] = _DB
os.environ['DB_PATH'] = _DB
os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
os.environ['SKIP_INIT_SEED'] = '1'
os.environ['FOOTER_POSTAL_ADDRESS'] = \
    '2006 Ridgeline Road, Clearwater, FL 33755'
os.environ.pop('RESEND_API_KEY', None)

SQUARE_STARTER = ('https://checkout.square.site/merchant/'
                  'ML0ATKVTPFD57/checkout/QMK4HWQVJ2VDRCPG5TZ4CDE3')
SQUARE_STANDARD = ('https://checkout.square.site/merchant/'
                   'ML0ATKVTPFD57/checkout/ZO2FB672TWKJCKHBMJNZJZYV')
SQUARE_PREMIUM = ('https://checkout.square.site/merchant/'
                  'ML0ATKVTPFD57/checkout/R55FXJ2ZZCZGI2CVPE2AUA76')


def _events_for(email):
    conn = sqlite3.connect(_DB)
    conn.row_factory = sqlite3.Row
    try:
        import customer_crm
        customer_crm.ensure_tables(conn)
        rows = conn.execute(
            "SELECT ce.* FROM customer_events ce"
            " JOIN subscribers s ON s.id = ce.subscriber_id"
            " WHERE s.email = ?", (email,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


class LandingPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.m = app_module
        cls.client = app_module.app.test_client()
        cls.page = cls.client.get('/sales').get_data(as_text=True)

    def setUp(self):
        # Customer-Journey Fix Wave (Finding 8): a signup answers ok
        # only when its welcome send is confirmed — a failed send is
        # an honest error, never a silent ok. The signup tests below
        # therefore run the door in a working-delivery lab: simulated
        # sends on, and the asset-rights record seeded (the deploy
        # precondition, scripts/backfill_asset_registry.py) so the
        # photographed welcome letter passes the asset gate. That is
        # the state their 200 assertions always described.
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        try:
            import json
            import asset_registry as _ar
            from db import get_connection as _gc
            _c = _gc()
            try:
                _ar.ensure_tables(_c)
            finally:
                _c.close()
            with open(os.path.join(REPO_ROOT, 'asset_rights_seed.json'),
                      encoding='utf-8') as _f:
                _seed = json.load(_f)
            for _rec in _seed.get('rights', []):
                self.m.execute_sql(
                    "INSERT OR IGNORE INTO asset_rights "
                    "(ref_key, kind, licence, basis, manifest_ref, "
                    "recorded_at) VALUES (?, ?, ?, ?, ?, "
                    "CURRENT_TIMESTAMP)",
                    (_rec.get('ref_key'), _rec.get('kind'),
                     _rec.get('licence'), _rec.get('basis'),
                     _rec.get('manifest_ref')), commit=True)
        except Exception:
            pass

    # ---------- the route + the copy contract ----------

    def test_01_sales_route_serves_200(self):
        resp = self.client.get('/sales')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/html', resp.content_type)

    def test_02_copy_matches_verified_product(self):
        p = self.page
        # Trial: 3 days, no card (the site's main funnel).
        self.assertIn('3-day free trial', p)
        self.assertIn('No credit card', p)
        # Prices + cadence (Tier Truth: Starter WEEKLY digest,
        # Standard/Premium daily; billed monthly on the 1st).
        self.assertIn('$2.99', p)
        self.assertIn('Weekly AI digest', p)
        self.assertIn('$9.99', p)
        self.assertIn('$19.99', p)
        self.assertIn('billed monthly through Square', p)
        self.assertIn('1st of the month', p)
        # No invented tier features (F-3 discipline): the phrases the
        # Fix Wave 2 cleanup removed must not come back on this page.
        self.assertNotIn('Real-time AI Alerts', p)
        self.assertNotIn('VIP Support', p)
        self.assertNotIn('6:30', p)

    def test_03_copy_carries_lrh_refund_form(self):
        p = self.page
        self.assertIn('Ask, and we refund', p)
        self.assertIn('in full, at once', p)
        self.assertIn('3 months of the end of your last service', p)
        self.assertIn('refund reserve', p)
        self.assertIn('closed to further service', p)
        # The superseded MK 7-day outline stays superseded.
        self.assertNotIn('7-day', p)
        self.assertNotIn('Changed your mind', p)

    def test_04_signature_postal_meta_and_disclosure(self):
        p = self.page
        self.assertIn('Silvius Editorial / J. Farland', p)
        # Postal line is config-sourced (FOOTER_POSTAL_ADDRESS).
        self.assertIn('2006 Ridgeline Road, Clearwater, FL 33755', p)
        self.assertNotIn('[[POSTAL-ADDRESS]]', p)
        # Canonical/meta per the Fix Wave 2 pattern.
        self.assertIn('rel="canonical" href="https://silvius.world/sales"', p)
        self.assertIn('property="og:url" content="https://silvius.world/sales"', p)
        # AI disclosure, on the page, not hidden.
        self.assertIn('produced with AI systems', p)
        # Door set: the page sells only where doors are open.
        for country in ('United States', 'Canada', 'United Kingdom',
                        'Ireland', 'Spain', 'Australia', 'Japan',
                        'Switzerland', 'Singapore'):
            self.assertIn(country, p)

    def test_05_existing_doors_only(self):
        p = self.page
        # Paid CTAs land on the SAME Square hosted checkout doors the
        # homepage pricing cards use — no parallel signup, no new rail.
        for url in (SQUARE_STARTER, SQUARE_STANDARD, SQUARE_PREMIUM):
            self.assertIn(url, p)
        # The trial form posts to the existing flow.
        self.assertIn("fetch('/start-trial'", p)
        self.assertIn("landing_page: '/sales'", p)
        # No dead destinations: the retired /sales.html never returns,
        # and no third-party tracker/pixel ships on this page.
        self.assertNotIn('/sales.html', p)
        self.assertNotIn('googletagmanager', p)
        self.assertNotIn('connect.facebook.net', p)
        self.assertNotIn('cdn.jsdelivr', p)

    def test_06_no_dead_internal_links(self):
        hrefs = set(re.findall(r'href="(/[^"#]*)"', self.page))
        self.assertTrue(hrefs, 'page should carry internal links')
        for href in sorted(hrefs):
            if href.startswith('/assets/'):
                continue  # static assets are deploy-side, not routes
            resp = self.client.get(href)
            self.assertNotEqual(
                resp.status_code, 404, f'dead internal link: {href}')

    # ---------- attribution: the traffic-management point ----------

    def test_07_attribution_persists_to_signup_record(self):
        resp = self.client.post('/start-trial', json={
            'email': 'attr.reader@example.com',
            'preferred_topic': 'Travel',
            'source': 'sales',
            'landing_page': '/sales',
            'utm_source': 'chef-james-channel',
            'utm_medium': 'video-description',
            'utm_campaign': 'dec-launch',
            'lane': 'kitchen',
            'ref': 'yt-desc-01',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json().get('ok'))
        events = [e for e in _events_for('attr.reader@example.com')
                  if e['event_type'] == 'signup_attribution']
        self.assertEqual(len(events), 1,
                         'exactly one attribution event on the record')
        ev = events[0]
        self.assertEqual(ev['ref'], '/sales')
        for fragment in ('utm_source=chef-james-channel',
                         'utm_medium=video-description',
                         'utm_campaign=dec-launch',
                         'lane=kitchen', 'ref=yt-desc-01',
                         'landing_page=/sales'):
            self.assertIn(fragment, ev['note'])

    def test_08_plain_signup_writes_no_attribution_event(self):
        resp = self.client.post('/start-trial', json={
            'email': 'plain.reader@example.com',
            'preferred_topic': 'General',
        })
        self.assertEqual(resp.status_code, 200)
        events = [e for e in _events_for('plain.reader@example.com')
                  if e['event_type'] == 'signup_attribution']
        self.assertEqual(events, [],
                         'no tags on arrival -> no attribution row')

    def test_10_staging_input_blocks(self):
        """STAGING-2026-12-10-AI-SALES-FORCE-ARCHITECTURE §2, adopted
        where it strengthens the page: Relevance -> Mechanism ->
        Confidence -> Action; hero = one email field + one CTA; the
        3-step mechanism; the objection block; FAQ <= 4; sticky mobile
        CTA; at most 2 form fields; NO social-proof numbers."""
        p = self.page
        # Block order on the page.
        order = [p.index('id="hero-form"'), p.index('Curate'),
                 p.index('id="pricing"'), p.index('id="trial"')]
        self.assertEqual(order, sorted(order))
        # Mechanism visual: Curate -> Analyze -> Deliver.
        mech = [p.index(w) for w in ('Curate', 'Analyze', 'Deliver')]
        self.assertEqual(mech, sorted(mech))
        # Hero: exactly one field (the email), one dominant CTA.
        hero = p[p.index('id="hero-form"'):p.index('</form>')]
        self.assertEqual(hero.count('<input'), 1)
        self.assertIn('id="hero-email"', hero)
        # The signup form: at most 2 fields (topic + email).
        form = p[p.index('id="trial-form"'):]
        form = form[:form.index('</form>')]
        self.assertEqual(form.count('<input') + form.count('<select'), 2)
        # Objection block — all three true of the live product.
        self.assertIn('No spam', p)
        self.assertIn('One-click unsubscribe', p)
        self.assertIn('never sold to third-party data brokers', p)
        # FAQ: at most 4 questions.
        self.assertLessEqual(p.count('class="faq"'), 4)
        self.assertGreaterEqual(p.count('class="faq"'), 1)
        # Sticky mobile CTA present.
        self.assertIn('class="sticky-cta"', p)
        # HARD EXCLUSIONS: no social-proof numbers, no featured-in
        # logos, no invented operator counts.
        self.assertNotIn('operators already inside', p)
        self.assertNotIn('Featured in', p)
        self.assertIsNone(re.search(r'Join [\d,]+\+? [Rr]eaders', p))

    # ---------- the neighbouring doors stay as verified ----------

    def test_09_neighbour_doors_unchanged(self):
        self.assertEqual(self.client.get('/reviews').status_code, 200)
        self.assertEqual(self.client.get('/grade').status_code, 401)
        self.assertEqual(
            self.client.get('/api/unlock-edition').status_code, 401)
        self.assertIn('sales',
                      self.client.get('/sitemap.xml')
                      .get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
