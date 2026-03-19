Deployment checklist

1. Ensure environment variables are set on the host (Render / VPS / Docker):
   - `ADMIN_API_KEY` (strong secret)
   - `DATABASE_URL` (e.g. postgres://... or sqlite path)
   - `OPENAI_API_KEY` or `GEMINI_API_KEY` as applicable
   - `APP_VERSION` (optional)
   - `EXECUTION_MODE` set to `REAL` for production

2. Start command (Render):

   waitress-serve --host=0.0.0.0 --port=$PORT app:app

3. Build & deploy steps (manual):
   - git push origin main
   - Watch deployment logs for "Serving on http://0.0.0.0:10000" or similar
   - Verify `/api/health` and `/admin` load

4. Post-deploy verification:
   - Visit `/admin`, set Admin Key, verify protected endpoints
   - Test Remove on Operator CRM (Growth & Leads)
   - Run a delivery dry-run if safe (or check recent_missions in `/api/admin/stats`)

5. Rollback plan:
   - If deploy fails, revert to previous commit: `git revert <sha>` or restore tag
   - If DB migration required, restore DB backup before applying migrations

6. Notes:
   - Remove `empire_customers.db` from VCS and keep DB backups outside repo.
   - Add secrets to your hosting provider instead of checking them into repo.
