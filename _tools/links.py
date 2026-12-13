from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

LINK_RE = re.compile(r"\[[^\]]*\]\((<[^>]+>|[^)\s]+)\)")
TICK_RE = re.compile(r"`([^`\s]+)`")
HEADING_RE = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
IMPORT_RE = re.compile(r"^@(\S+\.md)\s*$")
SKIP_DIRS = {"node_modules", "_archive", "_templates", "__pycache__"}


def looks_like_path(text: str) -> bool:
    if text.startswith("$") or "{" in text or "<" in text or "*" in text:
        return False
    if re.match(r"^[a-z]+://", text):
        return False
    return "/" in text or bool(re.search(r"\.\w{1,5}$", text))


def fence_states(lines: list[str]) -> list[bool]:
    states: list[bool] = []
    fence: str | None = None
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            states.append(True)
            marker = stripped[:3]
            fence = None if fence == marker else (fence or marker)
            continue
        states.append(fence is not None)
    return states


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(args[0]).resolve() if args else Path(__file__).resolve().parents[1]
    broken: list[str] = []
    checked = 0
    files = sorted(
        path
        for path in root.rglob("*.md")
        if not any(part.startswith(".") or part in SKIP_DIRS for part in path.relative_to(root).parts[:-1])
    )
    for path in files:
        relative = path.relative_to(root).as_posix()
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        in_inputs = False
        for line, fenced in zip(lines, fence_states(lines), strict=True):
            if fenced:
                continue
            heading = HEADING_RE.match(line)
            if heading:
                in_inputs = heading.group(1).strip().lower() == "inputs"
                continue
            import_match = IMPORT_RE.match(line.strip())
            if import_match and not import_match.group(1).startswith(("/", "~")):
                checked += 1
                if (
                    not (path.parent / import_match.group(1)).exists()
                    and not (root / import_match.group(1).lstrip("./")).exists()
                ):
                    broken.append(f"{relative}: @{import_match.group(1)}")
            for match in LINK_RE.finditer(line):
                target = match.group(1)
                if target.startswith("<") and target.endswith(">"):
                    target = target[1:-1]
                if re.match(r"^[a-z]+:", target) or target.startswith("#") or "{" in target:
                    continue
                checked += 1
                destination = (path.parent / urllib.parse.unquote(target.split("#")[0])).resolve()
                if not destination.exists():
                    broken.append(f"{relative}: {target}")
            if in_inputs and re.match(r"\s*[-*]\s", line):
                strict = "reference" in line.lower()
                for match in TICK_RE.finditer(line):
                    candidate = match.group(1)
                    if not looks_like_path(candidate):
                        continue
                    checked += 1
                    hits = [(path.parent / candidate).resolve(), (root / candidate).resolve()]
                    if strict:
                        ok = any(hit.exists() for hit in hits)
                    else:
                        ok = any(hit.exists() or hit.parent.is_dir() for hit in hits)
                    if not ok:
                        broken.append(f"{relative}: input `{candidate}`")
    for item in broken:
        print(item)
    print(f"{len(files)} files, {checked} links and inputs checked, {len(broken)} broken")
    return 1 if broken else 0


if __name__ == "__main__":
    raise SystemExit(main())
