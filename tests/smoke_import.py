import os
import tempfile
import importlib.util

# Use a temporary DB file so tests do not touch the repo DB
os.environ['SILVIUS_DB_PATH'] = tempfile.NamedTemporaryFile(delete=False).name

spec = importlib.util.spec_from_file_location('silvius_app', 'app.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Run ensure_basic_tables to exercise DB helpers
mod.ensure_basic_tables()
print('ENSURE_DONE')
