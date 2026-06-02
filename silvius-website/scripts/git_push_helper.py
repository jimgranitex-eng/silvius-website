import subprocess, sys
from pathlib import Path
p = Path(__file__).resolve().parent.parent
print('cwd:', p)
commands = [
    ['git', 'status', '--porcelain'],
    ['git', 'add', '-A'],
    ['git', 'commit', '-m', 'Manual: resolve merge markers and stabilize init/startup'],
    ['git', 'push', 'origin', 'main'],
    ['git', 'rev-parse', '--abbrev-ref', 'HEAD'],
    ['git', 'remote', '-v'],
]
for cmd in commands:
    try:
        print('\n$', ' '.join(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(p))
        print('returncode:', r.returncode)
        if r.stdout:
            print('STDOUT:\n', r.stdout)
        if r.stderr:
            print('STDERR:\n', r.stderr)
    except Exception as e:
        print('EXCEPTION:', e)
        sys.exit(1)
print('\nDone')
