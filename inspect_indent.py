import sys
p='app.py'
with open(p,'rb') as f:
    lines=f.readlines()
start=640
end=680
for i in range(start,end+1):
    if i-1 < len(lines):
        ln=lines[i-1]
        lead=''
        for ch in ln:
            if ch in (9,32):
                lead += ('\t' if ch==9 else ' ')
            else:
                break
        print(f"{i}: lead:[{lead}] repr:{ln[:80]!r}")
    else:
        print(f"{i}: <no line>")
