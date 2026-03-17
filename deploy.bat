@echo off
color 0A
echo ==========================================
echo    EMPIRE DELIVERY: AUTO-DEPLOY INITIATED
echo ==========================================
echo.

echo [1/3] Staging all modified files...
git add .

echo [2/3] Committing to secure pipeline...
git commit -m "Automated System Update"

echo [3/3] Forcing push to live Render server...
git push origin main -f

echo.
echo ==========================================
echo    DEPLOYMENT COMPLETE. RENDER IS BUILDING.
echo ==========================================
