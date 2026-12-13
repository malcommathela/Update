# Upstream ICM attribution

- Method: Interpretable Context Methodology (ICM Architect skill), built in ICM Build mode.
- Canonical upstream repository: `RinDig/icm-architect` (https://github.com/RinDig/icm-architect)
- Pinned commit: `8bc2f5610d3843b3ffa31a142effe6b6337fef3c` ("Merge pull request #15 from RinDig/any-harness", 2026-10-23)
- License: MIT, copyright Jake Van Clief. The upstream `LICENSE` file governs any adapted template text or scripts; keep this attribution with the workspace.
- Read before designing: upstream `SKILL.md`, `references/core.md`, `references/forms.md`, `references/system-map.md`, and templates under `assets/templates/`.

## Mirror reconciliation

`tEhThing/RinDig-icm-architect` also exists on GitHub. It was checked during issue #1 investigation: its head commit (`b20fb450...`, "Add System map form", 2026-08-14) predates the canonical repository's any-harness merge, and the repository name marks it as a mirror of RinDig's work rather than the origin. The canonical `RinDig/icm-architect` repository is therefore the pinned source; the mirror is not used.

## What was taken from upstream

- The ten ICM invariants, Build mode, and the walk test (applied in `stages/` contracts and `map/`).
- Form choices: Pipeline + Record library + System map (see root `CONTEXT.md`).
- Naming pointers: `CLAUDE.md` holds `@AGENTS.md`; `GEMINI.md` holds `@./AGENTS.md`.
- Template shapes for the entry file, stage contracts, object and process cards (adapted into `_templates/` and `map/`).

## Deliberate deviations

- `_tools/links.py` is a smaller original checker written for this workspace (stdlib only, no comments per project rule) implementing the upstream link/input resolution checks, plus skipping `$UPDATE_WORKSPACE` working paths that live outside the product repo.
