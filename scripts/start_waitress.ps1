# Local helper: install deps and run Waitress on port 10000
python -m pip install -r requirements.txt
waitress-serve --port=10000 app:app
