import traceback

def diag(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            src = f.read()
        compile(src, path, 'exec')
        print('COMPILE_OK')
    except Exception:
        traceback.print_exc()

if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print('usage: diag_parse.py <file>')
        sys.exit(2)
    diag(sys.argv[1])
