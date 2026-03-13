# Local helper: install deps and run Waitress on port 10000
# Ensure the script runs from the repository scripts folder so imports like
# `app:app` resolve correctly even when the caller's cwd differs.
Push-Location $PSScriptRoot
python -m pip install -r requirements.txt
waitress-serve --port=10000 app:app
Pop-Location
