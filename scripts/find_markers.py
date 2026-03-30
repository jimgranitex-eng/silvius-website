from pathlib import Path
import sys


def has_conflict_marker(line: str) -> bool:
    t = line.strip()
    return t.startswith('<<<<<<<') or t.startswith('=======') or t.startswith('>>>>>>>')


def main() -> int:
    target = Path('app.py')
    if not target.exists():
        print("ERROR: app.py not found")
        return 2

    hits = []
    for i, line in enumerate(target.read_text(encoding='utf-8', errors='ignore').splitlines(), start=1):
        if has_conflict_marker(line):
            hits.append((i, line))

    if hits:
        print("Conflict markers found in app.py:")
        for i, line in hits:
            print(i, repr(line))
        return 1

    print("No conflict markers found in app.py")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
