Render deploy and local test instructions

1. Ensure `.env` / host secrets include at minimum:
- `ADMIN_API_KEY` (required; admin routes fail closed if missing)
- `DB_PATH` or a production DB equivalent
- `RESEND_API_KEY` (required for live sends). If omitted, delivery is blocked by default.
  To explicitly allow simulated sends for local testing set `ALLOW_SIMULATE_DELIVERY=1` (not recommended in production).
- `REDIS_URL` (required only for Celery workers)
- `SKIP_INIT_SEED=0` in production unless you intentionally want to skip boot seeding

2. `requirements.txt` now includes the runtime web stack plus:
- `bleach` for HTML sanitization
- `celery[redis]` and `redis` for background workers

3. Set Render service Start Command to:

waitress-serve --host=0.0.0.0 --port=$PORT app:app

4. Optional worker command:

celery -A celery_app worker --loglevel=info --concurrency=4

5. Push to GitHub and watch Render logs. Look for:
- "Serving on http://0.0.0.0:10000"
- any initial seed / health check messages
- no `ADMIN_API_KEY missing` warnings

6. If deploy fails with `ModuleNotFoundError`, confirm `requirements.txt` is in the repository root and redeploy.

Local test (PowerShell):

```powershell
$env:ADMIN_API_KEY = 'your-test-admin-key'
$env:SKIP_INIT_SEED = '1'
python -m pip install -r requirements.txt
waitress-serve --host=0.0.0.0 --port=10000 app:app
```

Browser diagnostic (paste into DevTools Console on admin page):

```javascript
(async () => {
  const BACKEND = window.BACKEND_URL || '';
  const out = { backend: BACKEND };
  try {
    const r = await fetch(`${BACKEND}/api/health`, { cache: 'no-store' });
    out.health = { status: r.status, ok: r.ok, body: await r.json().catch(()=>null) };
  } catch (e) { out.healthError = String(e); }
  console.log('Empire connectivity diagnostic:', out);
})();
```
