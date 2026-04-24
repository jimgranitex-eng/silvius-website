import importlib
import traceback

def main():
    try:
        importlib.invalidate_caches()
        m = importlib.import_module('app')
        print('IMPORT_OK', hasattr(m, 'app'))
    except Exception:
        traceback.print_exc()
        print('IMPORT_ERROR')

if __name__ == '__main__':
    main()
