import os
os.environ['SILVIUS_DB_PATH'] = r'c:\Users\ssjin\silvius-mainfix\silvius_data.db'

try:
    import importlib
    app = importlib.import_module('app')
    print('Imported app successfully')
    print('App file:', getattr(app, '__file__', 'unknown'))
    print('Has seed_reservoir_if_empty:', hasattr(app, 'seed_reservoir_if_empty'))
    print('Attributes:', [a for a in dir(app) if not a.startswith('_')])
except Exception as e:
    import traceback
    traceback.print_exc()
    print('IMPORT FAILED')
