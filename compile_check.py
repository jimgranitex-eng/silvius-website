import logging
import py_compile, traceback, sys

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

try:
    py_compile.compile('app.py', doraise=True)
    logging.info('COMPILE_OK')
except Exception:
    traceback.print_exc()
    sys.exit(1)
