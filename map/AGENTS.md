# System Map - Update

A walkable graph of this codebase: nouns (objects), verbs (processes) and change impacts (effects). The code is the source of truth; cards cite it and never replace it.

## Name collisions

- "Update" the product = the `update/` Python package and the `update` CLI.
- "Store" = `update/store.py`. "Workspace" = the private local data folder, not this repo.
- "Check" = one maintenance pipeline run (`update check`), also one ICM stage check. Context decides.
- "Release" = one stored upstream release record, never an installation.

## Where to go

| Question | Go to |
|---|---|
| What is component X? | `objects/core/` or `objects/adapters/` card via generated `_index.md` |
| How does a run move? | `processes/` |
| If I change X, what else moves? | `effects/CONTEXT.md`, then the card's Hits |
| What are the allowed card fields? | `_meta/schema.md` |
