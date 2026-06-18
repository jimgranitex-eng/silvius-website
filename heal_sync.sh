#!/bin/bash
# Silvius Empire A++ Synchronization Utility
set -e # Exit immediately if a command exits with a non-zero status

echo "Initiating Forensic Purge..."
bash cleanup.sh || { echo "Cleanup failed, aborting sync"; exit 1; }

# Safety Check: Ensure we are on the main branch
CURRENT_BRANCH=$(git rev-parse --abbrev-ref HEAD)
if [ "$CURRENT_BRANCH" != "feat/v6.9-premium-facelift" ]; then
    echo "CRITICAL: Branch misalignment. Target: feat/v6.9-premium-facelift. Found: $CURRENT_BRANCH. Aborting."
    exit 1
fi

echo "Staging healed code for deployment..."
git add .

# Only commit if there are changes
if git diff-index --quiet HEAD --; then
    echo "No changes detected. Skipping commit."
else
    git commit -m "Forensic Sync: $(date +'%Y-%m-%d %H:%M:%S') - A++ Stability Overhaul"
fi

echo "Pushing to GitHub..."
git push origin feat/v6.9-premium-facelift
echo "DEPLOYMENT LIVE: Forensic Sync Complete. Tank is Synced."