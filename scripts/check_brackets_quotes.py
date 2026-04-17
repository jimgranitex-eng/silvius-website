import sys
p = 'c:/Users/ssjin/silvius-mainfix/app.py'
s = open(p, 'r', encoding='utf-8').read()

pairs = {'(':')','[':']','{':'}'}
stack = []
line=1
col=0
for i,ch in enumerate(s):
    col += 1
    if ch == '\n':
        line += 1
        col = 0
        continue
    if ch in '([{':
        stack.append((ch,line,col))
    elif ch in ')]}':
        if not stack:
            print('Unmatched closing', ch, 'at', line, col)
            sys.exit(0)
        top, l, c = stack.pop()
        if pairs[top] != ch:
            print('Mismatched', top, 'at', l, c, 'with', ch, 'at', line, col)
            sys.exit(0)

if stack:
    print('Unclosed opener', stack[-1])
else:
    print('Brackets look balanced')

# crude quote check
single = double = triple_single = triple_double = 0
for i in range(len(s)):
    if s[i:i+3] == "'''":
        triple_single += 1
    if s[i:i+3] == '"""':
        triple_double += 1
    if s[i] == "'":
        single += 1
    if s[i] == '"':
        double += 1

print('single quotes:', single, 'double quotes:', double, "triple single:", triple_single, 'triple double:', triple_double)
