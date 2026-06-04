import importlib
m = importlib.import_module('app')
print('HAS_APP_ATTR', hasattr(m, 'app'))
print('APP_TYPE', type(getattr(m, 'app', None)))
print('APP_NAME', getattr(m, 'app', None))
