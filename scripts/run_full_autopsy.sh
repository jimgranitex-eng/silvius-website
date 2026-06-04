#!/usr/bin/env bash
# Run full autopsy: refill, morning prep, AI diagnostics, trial signup, inspect DB
# Usage: from project root: bash ./scripts/run_full_autopsy.sh
set -e
echo "Starting full autopsy script..."

if [ ! -f ./app.py ]; then
  echo "Warning: app.py not found in current directory. Please run from project root." >&2
fi

echo "Searching for Flask(...) in Python files..."
grep -R --line-number "Flask(" || true

# Run refill
echo "Running refill_tank.py to seed reservoir..."
python3 -u refill_tank.py | egrep "GENERATED_BRIEF_PREVIEW|Banked article|Refill complete" || true

# Run morning prep
echo "Running morning prep (scripts/run_morning_prep_local.py)..."
python3 scripts/run_morning_prep_local.py || true

# Call diagnostics endpoint if ADMIN_API_KEY is set
if [ -n "$ADMIN_API_KEY" ]; then
  echo "Calling /api/admin/ai-diagnostics..."
  curl -s -H "X-Admin-Key: $ADMIN_API_KEY" "http://localhost:5000/api/admin/ai-diagnostics?topic=General" | jq . || true
else
  echo "ADMIN_API_KEY not set; skipping admin diagnostics endpoint." >&2
fi

# Trigger trial signup
echo "Triggering trial signup (requires server on http://localhost:5000)..."
curl -s -X POST http://localhost:5000/start-trial -H "Content-Type: application/json" -d '{"email":"test+ai@local","preferred_topic":"General"}' || true

# Inspect reservoir
python3 scripts/inspect_reservoir.py || true

echo "Full autopsy script complete. Paste any important output back to the helper for analysis."