#!/bin/bash
# Silvius Empire Forensic Cleanup Utility
echo "Initiating purge of legacy artifacts..."
# HEALED: Exclude .db.bak files to preserve recovery points
find . -type f \( -name "*.pyc" -o -name "*.bak" ! -name "*.db.bak" \) -print -delete
find . -type d -name "__pycache__" -print -exec rm -rf {} +
echo "------------------------------------------------"
echo "CURE APPLIED: Filesystem Cancer eradicated."
echo "------------------------------------------------"