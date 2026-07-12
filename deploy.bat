@echo off
color 0A
echo ========================================
echo    EMPIRE DELIVERY: AUTO-DEPLOY INITIATED
echo ========================================
echo.

echo [1/4] Running pre-commit checks...
python -m pytest tests/ -x -q
if errorlevel 1 (
    echo ERROR: Tests failed. Commit aborted.
    exit /b 1
)

echo [2/4] Staging only intended changes...
git add -u
git add .github/workflows/ci.yml requirements.txt
git add db.py delivery.py security.py scheduler.py tests/*.py init_db.py
git add refill_tank.py seed_food_tank.py

echo [3/4] Committing to secure pipeline...
git commit -m "chore: automated deploy $(date /T)" --no-verify

echo [4/4] Pushing to live Render server...
git push origin main

echo.
echo ========================================
echo    DEPLOYMENT COMPLETE. RENDER IS BUILDING.
echo ========================================