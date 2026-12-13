---
type: object
cluster: core
universe: live
status: verified
entity: update/versions.py
---

# Versions

Version parsing, comparison and range satisfaction for every ecosystem. "Version" here always preserves the original string elsewhere; this module only compares.

## Why this shape

Lexical sorting picks wrong upgrades (`1.9` over `1.10`, `r9` over `r12`). One shared comparator prevents each subsystem inventing its own ordering.

## Shape

- `parse_version` / `normalize_version`: strip leading `v`, split epoch and build metadata, keep prerelease identifiers.
- `compare_versions`: SemVer precedence for numeric cores (prerelease < release, numeric identifiers numerically), numeric-token fallback for non-SemVer strings.
- `channel_of`, `bump_kind`, `satisfies` (caret/tilde/comparison clauses, `||` alternatives).

Citations: `update/versions.py:24` parse_version area, `update/versions.py:128` bump_kind area

## Connected to

- **owns:** version ordering semantics
- **owned-by:** releases, dependencies, evaluate
- **joins:** records (stores original strings it never rewrites)
- **looks-like-but-is-not:** not a registry client; it never fetches

## If you change this

- **Hits:** candidate selection in evaluate, mismatch detection in deps, sorting in releases
- **Does not hit:** store IO, harness adapters

## Surfaces

| Surface | Role |
|---|---|
| releases, deps, evaluate | reads (compare/satisfies) |
| CLI | none direct |

## See

- Source: `update/versions.py`
