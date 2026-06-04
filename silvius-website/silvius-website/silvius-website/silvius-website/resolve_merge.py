from pathlib import Path
from shutil import copyfile
import argparse


def resolve_conflicts(target: Path, keep_side: str = 'incoming') -> int:
    """
    Resolve git conflict markers in `target`.
    keep_side:
      - incoming: keep lines between ======= and >>>>>>>
      - current:  keep lines between <<<<<<< and =======
    """
    if not target.exists():
        print(f"ERROR: file not found: {target}")
        return 2

    bak = target.with_suffix(target.suffix + '.bak')
    copyfile(target, bak)

    text = target.read_text(encoding='utf-8', errors='ignore')
    lines = text.splitlines()
    out = []
    state = 'normal'  # normal | current | incoming | skip

    for line in lines:
        s = line.strip()
        if s.startswith('<<<<<<<'):
            state = 'current'
            continue
        if state in ('current', 'skip') and s.startswith('======='):
            state = 'incoming'
            continue
        if state in ('current', 'incoming', 'skip') and s.startswith('>>>>>>>'):
            state = 'normal'
            continue

        if state == 'normal':
            out.append(line)
        elif state == 'current' and keep_side == 'current':
            out.append(line)
        elif state == 'incoming' and keep_side == 'incoming':
            out.append(line)

    target.write_text('\n'.join(out) + '\n', encoding='utf-8')
    print(f"Resolved conflict markers in {target}; backup written to {bak}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='Resolve merge conflict markers in a text file.')
    parser.add_argument('file', nargs='?', default='app.py', help='Target file (default: app.py)')
    parser.add_argument('--keep', choices=['incoming', 'current'], default='incoming', help='Which side to keep')
    args = parser.parse_args()
    return resolve_conflicts(Path(args.file), keep_side=args.keep)


if __name__ == '__main__':
    raise SystemExit(main())
