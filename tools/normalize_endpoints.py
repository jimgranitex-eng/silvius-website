import re, os
inp = 'tools/missing_endpoints.txt'
out = 'tools/normalized_missing_endpoints.txt'
if not os.path.exists(inp):
    print('missing input')
    raise SystemExit(1)
pat = re.compile(r"(/api[^\s'\"<>]*)")
normalized = []
with open(inp,'r',encoding='utf-8') as f:
    for line in f:
        s = line.strip()
        if not s or s.startswith('/api.'):
            continue
        # remove trailing punctuation
        s = re.sub(r"[\`\"\;\)\]\}\.,]+$", '', s)
        # strip querystring
        s = s.split('?',1)[0]
        # replace ${var} or {var} with <param>
        s = re.sub(r"\$\{[^}]*\}", '<param>', s)
        s = re.sub(r"\{[^}]*\}", '<param>', s)
        # replace multiple slashes
        s = re.sub(r"//+", '/', s)
        # ignore entries that are just '/api' or '/api/*'
        if s.strip() in ('/api', '/api/*', '/api/[^'):
            continue
        normalized.append(s)
# unique preserve order
seen = set()
uniq = []
for x in normalized:
    if x not in seen:
        seen.add(x)
        uniq.append(x)
with open(out,'w',encoding='utf-8') as f:
    for x in uniq:
        f.write(x + '\n')
print(f'Wrote {len(uniq)} normalized endpoints to {out}')
