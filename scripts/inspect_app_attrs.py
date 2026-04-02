import app
print('has execute_sql:', hasattr(app, 'execute_sql'))
print('has fetch_one:', hasattr(app, 'fetch_one'))
print('has get_db:', hasattr(app, 'get_db'))
print('attrs:', [n for n in dir(app) if n.startswith('execute') or n.startswith('fetch') or n.startswith('get_')])
