with open('app.py','rb') as f:
    b = f.read(400)
print(' '.join(f'{x:02x}' for x in b[:400]))
