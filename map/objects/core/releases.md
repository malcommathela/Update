---
type: object
cluster: core
universe: live
status: verified
entity: update/releases.py
---

# Releases

Authoritative upstream release adapters: GitHub Releases/tags, npm registry, PyPI, crates.io, Go proxy, winget-pkgs version directories, Scoop bucket manifests, plus OSV advisories. Registry identity and GitHub identity are distinct sources.

## Why this shape

Only the registry that served the installed package can say what versions exist; GitHub alone would conflate repository tags with published packages. Failures must preserve stored history, so fetching and storing are separate steps.

## Shape

- Transport injection: `fetch_json` handles pagination callers, 429 rate limits with `Retry-After`, 5xx retries, offline refusal.
- Adapters return `make_release` records with source evidence; drafts excluded; tags only as fallback when no releases exist, with `published_at: null`.
- WinGet adapter lists version directories under `manifests/<initial>/<PackageIdentifier segments>` in microsoft/winget-pkgs via the GitHub Contents API; Scoop adapter reads the bucket manifest (`bucket/<app>.json`) from a GitHub-hosted bucket repo. Non-GitHub Scoop buckets raise `UnsupportedSourceError`.
- `fetch_component_releases` resolves explicit source first, then ecosystem defaults, else `UnsupportedSourceError`.
- `osv_advisories` returns ids plus an error note; never invents vulnerability status.

Citations: `update/releases.py:140` github_releases, `update/releases.py:212` npm_package (plus pypi/crates/go/winget/scoop adapters in the same file), `update/releases.py:490` fetch_component_releases, `update/releases.py:462` osv_advisories

## Connected to

- **owns:** upstream source semantics
- **owned-by:** CLI check/releases pipeline
- **joins:** versions (channel), records (release shape), OSV (advisories)
- **looks-like-but-is-not:** not installation state; storing a release changes no inventory

## If you change this

- **Hits:** evaluate candidate pools, e2e fixtures, failure reporting
- **Does not hit:** discovery parsers, harness adapters

## Surfaces

| Surface | Role |
|---|---|
| registries/APIs | reads |
| store | writes Release History only |

## See

- Source: `update/releases.py`
