import sys
p = 'c:/Users/ssjin/silvius-mainfix/app.py'
with open(p, 'rb') as f:
    b = f.read()
s = b.decode('utf-8', errors='surrogatepass')
print('len', len(s))
print('index of \\U:', s.find('\\U'))
print('index of \\u:', s.find('\\u'))
# show lines around first occurrences if any
for token in ('\\U', '\\u'):
    idx = s.find(token)
    if idx >= 0:
        start = max(0, idx-80)
        print('---', token, 'context:')
        print(s[start:idx+80])
