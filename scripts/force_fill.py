import os
import importlib.util

# Ensure the script uses the same DB as the app
os.environ['SILVIUS_DB_PATH'] = r'c:\Users\ssjin\silvius-mainfix\silvius_data.db'

APP_PATH = r'C:\Users\ssjin\silvius-mainfix\app.py'

def load_app_module(path):
    spec = importlib.util.spec_from_file_location('silvius_app', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

if __name__ == '__main__':
    print('=== FORCE FILL: Starting seed_reservoir_if_empty for General Intelligence ===')
    app = load_app_module(APP_PATH)
    if hasattr(app, 'seed_reservoir_if_empty'):
        app.seed_reservoir_if_empty('General Intelligence')
        print('=== FORCE FILL: Completed ===')
    else:
        print('ERROR: seed_reservoir_if_empty not found in', APP_PATH)
