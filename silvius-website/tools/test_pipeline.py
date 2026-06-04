import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from app import app


if __name__ == '__main__':
    print('Registered routes:')
    for r in sorted(app.url_map.iter_rules(), key=lambda x: str(x)):
        print(str(r))
