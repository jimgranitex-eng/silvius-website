with open('templates/admin.html', 'r', encoding='utf-8') as f:
    content = f.read()

import re
ids = re.findall(r'id="([^"]+)"', content)
from collections import Counter
dupes = {k: v for k, v in Counter(ids).items() if v > 1}
print('Duplicate IDs:', dupes)
print('Total IDs:', len(ids))