UI/Ops Hotfix: Add premium imagery to seasonal recipes and implement API catch-all to silence admin dashboard 404 polling

Date: 2026-04-11

Summary:
- Updated `generate_article_batch` to include Unsplash images in seasonal recipes and to inject a recipe image in the culinary bonus block.
- Enforced Fair Use guardrail (max 3 paragraphs from source) already present in function.
- Added an API catch-all route at `/api/<path:subpath>` to return a small JSON payload and prevent legacy frontend polling from generating 404 noise in logs.

Files changed:
- `app.py` (generate_article_batch seasonal recipes + recipe_html update, added api_catchall route)

Notes:
- This hotfix is primarily an ops/UX improvement and does not change legal approval workflows. Follow-up: integrate an AI-based synthesizer for fully original digests.
