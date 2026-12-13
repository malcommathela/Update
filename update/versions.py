from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cmp_to_key
from typing import Any

_CORE_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?$")
_EPOCH_RE = re.compile(r"^(\d+)!(.+)$")
_PRERELEASE_WORDS = ("alpha", "beta", "rc", "pre", "dev", "snapshot", "nightly", "next", "canary")


@dataclass(frozen=True)
class VersionParts:
    original: str
    epoch: int
    core: tuple[int, ...] | None
    prerelease: tuple[str, ...] | None
    build: str | None
    is_semver: bool
    tokens: tuple[tuple[int, int, str], ...]


def parse_version(value: str) -> VersionParts:
    original = str(value).strip()
    text = original[1:] if original[:1] in ("v", "V") and len(original) > 1 and original[1].isdigit() else original
    epoch = 0
    epoch_match = _EPOCH_RE.match(text)
    if epoch_match:
        epoch = int(epoch_match.group(1))
        text = epoch_match.group(2)
    build = None
    if "+" in text:
        text, build = text.split("+", 1)
    core: tuple[int, ...] | None = None
    prerelease: tuple[str, ...] | None = None
    match = _CORE_RE.match(text)
    if match:
        core = tuple(int(part) for part in match.group(1).split("."))
        if match.group(2):
            prerelease = tuple(part for part in match.group(2).split(".") if part != "")
    tokens = tuple(
        (0, int(token), "") if token.isdigit() else (1, 0, token.lower())
        for token in re.findall(r"\d+|[A-Za-z]+", text.replace("-", ".").replace("_", "."))
    )
    return VersionParts(
        original=original,
        epoch=epoch,
        core=core,
        prerelease=prerelease,
        build=build,
        is_semver=core is not None and len(core) >= 1,
        tokens=tokens,
    )


def normalize_version(value: str) -> str:
    parts = parse_version(value)
    prefix = f"{parts.epoch}!" if parts.epoch else ""
    if parts.core is not None:
        core_text = ".".join(str(number) for number in parts.core)
        suffix = f"-{'.'.join(parts.prerelease)}" if parts.prerelease else ""
        return f"{prefix}{core_text}{suffix}"
    return f"{prefix}{parts.original.strip().lstrip('vV').lower()}"


def channel_of(value: str) -> str:
    parts = parse_version(value)
    lowered = parts.original.lower()
    if parts.prerelease:
        return "prerelease"
    if any(word in lowered for word in _PRERELEASE_WORDS):
        return "prerelease"
    return "stable"


def _compare_prerelease(left: tuple[str, ...] | None, right: tuple[str, ...] | None) -> int:
    if left is None and right is None:
        return 0
    if left is None:
        return 1
    if right is None:
        return -1
    for a, b in zip(left, right, strict=False):
        if a == b:
            continue
        a_numeric = a.isdigit()
        b_numeric = b.isdigit()
        if a_numeric and b_numeric:
            return -1 if int(a) < int(b) else 1
        if a_numeric:
            return -1
        if b_numeric:
            return 1
        return -1 if a < b else 1
    if len(left) == len(right):
        return 0
    return -1 if len(left) < len(right) else 1


def compare_versions(left: str, right: str) -> int:
    a = parse_version(left)
    b = parse_version(right)
    if a.epoch != b.epoch:
        return -1 if a.epoch < b.epoch else 1
    if a.core is not None and b.core is not None:
        width = max(len(a.core), len(b.core))
        a_core = a.core + (0,) * (width - len(a.core))
        b_core = b.core + (0,) * (width - len(b.core))
        if a_core != b_core:
            return -1 if a_core < b_core else 1
        return _compare_prerelease(a.prerelease, b.prerelease)
    a_tokens = a.tokens
    b_tokens = b.tokens
    width = max(len(a_tokens), len(b_tokens))
    for index in range(width):
        a_token = a_tokens[index] if index < len(a_tokens) else (0, 0, "")
        b_token = b_tokens[index] if index < len(b_tokens) else (0, 0, "")
        if a_token != b_token:
            return -1 if a_token < b_token else 1
    return _compare_prerelease(a.prerelease, b.prerelease)


def sort_versions(values: list[str], reverse: bool = True) -> list[str]:
    return sorted(values, key=cmp_to_key(compare_versions), reverse=reverse)


def bump_kind(current: str, candidate: str) -> str:
    a = parse_version(current)
    b = parse_version(candidate)
    if compare_versions(current, candidate) == 0:
        return "none"
    if a.core is None or b.core is None or len(a.core) < 3 or len(b.core) < 3:
        if a.core is not None and b.core is not None and a.core == b.core:
            return "prerelease"
        return "unknown"
    a_core = (a.core + (0, 0, 0))[:3]
    b_core = (b.core + (0, 0, 0))[:3]
    if a_core == b_core:
        return "prerelease"
    if a_core[0] != b_core[0]:
        return "major"
    if a_core[1] != b_core[1]:
        return "minor"
    return "patch"


def _caret_upper(parts: VersionParts) -> tuple[int, ...]:
    core = (parts.core or (0,)) + (0, 0, 0)
    if core[0] > 0:
        return (core[0] + 1, 0, 0)
    if core[1] > 0:
        return (0, core[1] + 1, 0)
    return (0, 0, core[2] + 1)


def _tilde_upper(parts: VersionParts) -> tuple[int, ...]:
    core = parts.core or (0,)
    if len(core) <= 1:
        return (core[0] + 1, 0, 0)
    return (core[0], core[1] + 1, 0)


def _core_text(core: tuple[int, ...]) -> str:
    return ".".join(str(number) for number in core)


def satisfies_clause(version: str, clause: str) -> bool:
    clause = clause.strip()
    if clause in ("", "*"):
        return True
    for operator in (">=", "<=", ">", "<", "=", "^", "~"):
        if clause.startswith(operator):
            target = clause[len(operator) :].strip()
            outcome = compare_versions(version, target)
            if operator == ">=":
                return outcome >= 0
            if operator == "<=":
                return outcome <= 0
            if operator == ">":
                return outcome > 0
            if operator == "<":
                return outcome < 0
            if operator == "=":
                return outcome == 0
            if operator == "^":
                upper = _core_text(_caret_upper(parse_version(target)))
                return outcome >= 0 and compare_versions(version, upper) < 0
            upper = _core_text(_tilde_upper(parse_version(target)))
            return outcome >= 0 and compare_versions(version, upper) < 0
    return compare_versions(version, clause) == 0


def satisfies(version: str | None, range_text: str | None) -> bool | None:
    if version is None or range_text is None:
        return None
    text = range_text.strip()
    if not text:
        return True
    for alternative in text.split("||"):
        clauses = [
            part.strip().strip(",") for part in re.split(r"\s+(?=[><=^~])|\s*,\s*", alternative.strip()) if part.strip()
        ]
        if clauses and all(satisfies_clause(version, clause) for clause in clauses):
            return True
    return False


def version_sort_key(value: str) -> Any:
    return cmp_to_key(compare_versions)(value)
