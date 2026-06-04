with open('app.py','rb') as f:
    b = f.read(400)
print(repr(b[:400]))
