Render deploy and local test instructions

1. Ensure `requirements.txt` includes:

flask
flask-cors
google-generativeai
requests
square
SQLAlchemy
waitress

2. Set Render service Start Command to:

waitress-serve --port=$PORT app:app

3. Push to GitHub and watch Render logs. Look for:

- "Collecting square..."
- "Successfully installed square..."
- "Serving on http://0.0.0.0:10000"

4. If deploy fails with ModuleNotFoundError, confirm `requirements.txt` is in the repository root and re-deploy.

Local test (PowerShell):

```powershell
python -m pip install -r requirements.txt
waitress-serve --port=10000 app:app
```

Browser diagnostic (paste into DevTools Console on admin page):

```javascript
(async () => {
  // Leave blank to use same-origin by default when running on staging/local.
  const BACKEND = window.BACKEND_URL || '';
  const out = { backend: BACKEND };
  try {
    const r = await fetch(`${BACKEND}/api/health`, { cache: 'no-store' });
    out.health = { status: r.status, ok: r.ok, body: await r.json().catch(()=>null) };
  } catch (e) { out.healthError = String(e); }
  console.log('Empire connectivity diagnostic:', out);
  try{ if (typeof showToast === 'function') showToast('Diagnostic complete — see Console for details.', 'info'); else console.log('Diagnostic complete — see Console for details.'); }catch(e){}
})();
```
