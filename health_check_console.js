// Paste this entire function into the browser console on admin page (F12 -> Console)
(async function masterHealthCheck() {
  const BACKEND = window.BACKEND_URL || (prompt('Backend URL', 'https://silvius-website.onrender.com') || '').trim();
  // For security do not persist admin key in localStorage. If provided, we will
  // call the login endpoint to receive an HttpOnly cookie for protected checks.
  const adminKey = (prompt('Admin API key (optional - leave blank to skip protected checks)', '') || '').trim();
  const out = { backend: BACKEND, timestamp: new Date().toISOString() };

  async function tryFetch(url, opts = {}) {
    try {
      const r = await fetch(url, opts);
      const body = await r.json().catch(() => null);
      return { ok: r.ok, status: r.status, url, body };
    } catch (e) {
      return { ok: false, status: null, url, error: String(e) };
    }
  }

  // 1) Health endpoint
  out.health = await tryFetch(`${BACKEND}/api/health`, { cache: 'no-store' });

  // 2/3) Protected checks: if adminKey provided, POST to /api/admin/login to
  // set an HttpOnly cookie, then perform protected fetches using credentials.
  if (adminKey) {
    try {
      const login = await tryFetch(`${BACKEND}/api/admin/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ key: adminKey }),
        credentials: 'include'
      });
      out.login = login;
      if (login && login.ok) {
        out.delivery = await tryFetch(`${BACKEND}/api/admin/delivery-status`, { credentials: 'include' });
        out.manager = await tryFetch(`${BACKEND}/api/admin/manager-status`, { credentials: 'include' });
      } else {
        out.delivery = { skipped: true, reason: 'login failed' };
        out.manager = { skipped: true, reason: 'login failed' };
      }
    } catch (e) {
      out.delivery = { error: String(e) };
      out.manager = { error: String(e) };
    }
  } else {
    out.delivery = { skipped: true };
    out.manager = { skipped: true };
  }

  // 4) Public stats (CORS check + basic backend reachability)
  out.stats = await tryFetch(`${BACKEND}/api/stats`, { cache: 'no-store' });

  // 5) Test POST to start-trial (do not create data if rate-limited) - best-effort
  try {
    const resp = await fetch(`${BACKEND}/start-trial`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: 'health-check@example.com' }) });
    out.start_trial = { status: resp.status, ok: resp.ok, body: await resp.json().catch(()=>null) };
  } catch (e) {
    out.start_trial = { error: String(e) };
  }

  console.log('=== Master Health Check ===');
  console.log(out);
  alert('Master Health Check complete — see Console for details.');
})();
