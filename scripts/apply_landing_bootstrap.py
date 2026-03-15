from __future__ import annotations

import argparse
import re
from pathlib import Path

MARKER_START = "<!-- mini-issue-bootstrap:start -->"
MARKER_END = "<!-- mini-issue-bootstrap:end -->"
SNIPPET_TEMPLATE = """{marker_start}
<script src=\"/static/mini-issue-loader.js\"></script>
<script>
(function () {{
    var landingVersion = \"{landing_version}\";
    if (document.body) {{
        document.body.dataset.landingVersion = landingVersion;
    }}
    if (typeof window.initMiniIssueBootstrap === \"function\") {{
        window.initMiniIssueBootstrap({{ landingVersion: landingVersion }});
    }}
}})();
</script>
{marker_end}
"""


def target_files(root: Path) -> list[Path]:
    matches = []
    for pattern in ("sales*.html", "sample*.html"):
        matches.extend(sorted(root.glob(pattern)))
    return [path for path in matches if path.is_file()]


def build_snippet(path: Path) -> str:
    return SNIPPET_TEMPLATE.format(
        marker_start=MARKER_START,
        marker_end=MARKER_END,
        landing_version=path.stem,
    ).strip()


def rewrite_legacy_redirects(content: str) -> str:
    pattern = re.compile(
        r"window\.location\.href\s*=\s*'index\.html\?email='\s*\+\s*encodeURIComponent\((.+?)\);"
    )
    return pattern.sub(r"window.instantDeliver({ email: \1 });", content)


def patch_file(path: Path, check: bool) -> tuple[str, str]:
    original = path.read_text(encoding="utf-8")
    rewritten = rewrite_legacy_redirects(original)
    changed = rewritten != original

    if MARKER_START in rewritten and MARKER_END in rewritten:
        if changed and not check:
            path.write_text(rewritten, encoding="utf-8")
            return (path.name, "rewritten")
        return (path.name, "skipped")
    if "</body>" not in rewritten.lower():
        return (path.name, "missing-body")

    body_index = rewritten.lower().rfind("</body>")
    snippet = "\n" + build_snippet(path) + "\n"
    updated = rewritten[:body_index] + snippet + rewritten[body_index:]

    if check:
        return (path.name, "would-patch")

    path.write_text(updated, encoding="utf-8")
    return (path.name, "patched")


def main() -> int:
    parser = argparse.ArgumentParser(description="Patch sales/sample landing pages with the mini-issue bootstrap.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="Repository root")
    parser.add_argument("--check", action="store_true", help="Preview changes without writing files")
    args = parser.parse_args()

    root = args.root.resolve()
    files = target_files(root)
    if not files:
        print("No sales/sample landing pages found.")
        return 1

    for path in files:
        name, status = patch_file(path, args.check)
        print(f"{status}: {name}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
