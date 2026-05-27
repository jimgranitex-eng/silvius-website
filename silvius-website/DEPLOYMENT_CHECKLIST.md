Deployment checklist

1. Ensure environment variables are set on the host (Render / VPS / Docker):
   - `ADMIN_API_KEY` (strong secret; required)
   - `DB_PATH` or production DB connection setting
    - `RESEND_API_KEY` (required for live delivery). If omitted, delivery is blocked by default.
       To explicitly allow simulated sends for local testing set `ALLOW_SIMULATE_DELIVERY=1` (not recommended in production).
   - `REDIS_URL` (required only for Celery workers)
   - `GEMINI_KEY` or other model keys if you enable model-backed generation
   - `SKIP_INIT_SEED=0` for normal production boot behavior

2. Start command (Render):

   waitress-serve --host=0.0.0.0 --port=$PORT app:app

3. Optional worker command:

   celery -A celery_app worker --loglevel=info --concurrency=4

4. Build & deploy steps (manual):
   - git push origin main
   - Watch deployment logs for "Serving on http://0.0.0.0:10000" or similar
   - Verify `/api/health` and `/admin` load
   - Verify no hardcoded admin-key warnings or missing env errors appear

5. Post-deploy verification:
   - Visit `/admin`, set Admin Key, verify protected endpoints
   - Check `/api/admin/seed-status`
   - Trigger a safe refill and confirm `delivery_logs` records simulated/sent status
   - Open a VIP unlock link and confirm either Diamond Miner or Flash Briefing layout renders correctly

6. Rollback plan:
   - If deploy fails, revert to previous commit: `git revert <sha>` or restore tag
   - If DB migration required, restore DB backup before applying migrations

7. Notes:
   - Keep `.env` out of version control.
   - Keep DB backups outside repo.
   - Add secrets to your hosting provider instead of checking them into repo.
