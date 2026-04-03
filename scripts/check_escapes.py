# Quick scanner to find backslash sequences in app.py which can trigger `unicodeescape` errors
import re
import sys
path = 'app.py'
try:
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for n, line in enumerate(f, 1):
            if '\\' in line:
                print(f"{n}: {line.rstrip()}")
except Exception as e:
    print('ERROR', e)
    sys.exit(2)
