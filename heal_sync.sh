#!/bin/bash
# Silvius Empire A++ Synchronization Utility
bash cleanup.sh

echo "Staging healed code for deployment..."
git add .
git commit -m "Forensic Sync: A++ Stability Overhaul & Indexing Fixes"

echo "Pushing to GitHub..."
git push origin main
echo "DEPLOYMENT TRIGGERED: Check Render.com dashboard for build status."