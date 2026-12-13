# Security and privacy review

Scope: shell execution, hook installation, local file handling, path handling, untrusted repository content, secrets. Verified by `tests/test_security.py`, `tests/test_discovery.py`, `tests/test_harness.py` and `tests/test_e2e.py`.

## Findings and controls

| Area | Control | Evidence |
|---|---|---|
| Shell execution | All commands are argv lists run with `shell=False`; no `os.system`, `eval`, or string-interpolated shell commands in the core | `update/discovery.py` `run_argv`; security test greps for `shell=True`, `os.system(`, `eval(` |
| Secret-bearing environment | `TOKEN`/`SECRET`/`PASSWORD`/`API_KEY`/`AUTHORIZATION`/`COOKIE` env vars are scrubbed before any subprocess runs | `scrub_env()` test |
| Hook payloads | Only tool name, cwd basename and known package-manager program name are persisted; full commands (possible secrets) are dropped | `extract_observation()` test asserts the token and full path never persist |
| Records | Secret-like keys are replaced with `[redacted]`; URL credentials are stripped, including inside free-text reasons | `rec.redact()` tests |
| Hook installation | Explicit `harness install`; refuses to overwrite an unrelated plugin file; merges JSON additively preserving user hooks; uninstall removes only Update entries | `tests/test_harness.py` install/uninstall cases |
| Local data location | Workspace defaults outside the repo (`~/.update/workspace`); store refuses an in-repository workspace unless `UPDATE_ALLOW_INREPO=1`; product repo contains only schemas and fake demo fixtures | `Store` guard test; `_templates/` contain only `demo` records |
| Path handling | Repository scanning skips hidden/vendor directories; project paths are resolved before git commands; backup destination must be outside the live workspace | `discover_repositories`, `Store.backup` |
| Untrusted content | Manifest/lockfile/output parsers are pure text parsers with malformed-input tests; nothing from a scanned repository is executed except the user's own configured test command after an approved update | `tests/test_deps.py`, `tests/test_discovery.py` |
| Update execution | Dry-run by default; explicit approval, major approval, dirty-worktree refusal, reversible branch for projects, post-update version verification before inventory changes | `tests/test_evaluate_execute.py` |
| Network | Read-only GETs to authoritative registries plus OSV query; offline mode performs no network calls; rate limits preserve stored history | `tests/test_releases.py`, `tests/test_e2e.py` |
| Integrity | Atomic writes (temp + fsync + replace) under a file lock; append-only maintenance JSONL; corruption preserved as `*.corrupt-*` for recovery | `tests/test_records_store.py` |

## Residual risks

- Package-manager commands run with the user's own credentials and network access by design, only after explicit approval; a malicious upstream release can still be harmful, which is why verification and maintenance history exist.
- Hook files live in the user's project; a project that commits Update hooks shares them with anyone who clones it, so review hook diffs before committing (install supports `--dry-run`).
- The local workspace contains real inventory (paths, project names). Treat `~/.update/workspace` as private: back it up deliberately (`update backup DIR`) and never commit it.
- Advisory coverage depends on OSV returning data for the exact package/version; unknown is reported as unknown.
