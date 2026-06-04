try:
    src = open('app.py', 'r', encoding='utf-8').read()
    compile(src, 'app.py', 'exec')
    print('OK')
except SyntaxError as e:
    out = f"SyntaxError: {e.msg} at line {e.lineno}, offset {e.offset}\n" + \
          ''.join([f"    {line}\n" for line in src.splitlines()[max(0,e.lineno-3):e.lineno+2]])
    with open('tools/syntax_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(out)
    print('SAVED_SYNTAX: tools/syntax_report.txt')
except Exception as e:
    with open('tools/syntax_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(str(e))
    print('SAVED_SYNTAX: tools/syntax_report.txt')
