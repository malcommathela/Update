# System map - how to walk it

Open `map/AGENTS.md`, then at most one cluster `_index.md`, then one card. Status lives on disk: card frontmatter `status`, plus test results.

## Universes

- **live**: implemented and wired into the CLI. Cite against these.
- **leftover**: present but not the main path.
- **ghost**: named in issues/docs but not implemented (for example `pnpm-lock.yaml` resolution). Do not build against ghosts.

## Inputs
- Reference (every run): `_meta/schema.md`
- Reference (every run): `../_shared/architecture.md`

Do NOT load: every card. The catalog exists so you do not slurp `objects/`.

## Process
1. Find the noun or verb card.
2. Read its Shape and Citations against the source file.
3. Before changing code, open `effects/CONTEXT.md` and the card's Hits / Does not hit.

## Outputs
- updated cards -> `objects/`, `processes/`
- regenerated `_index.md` per cluster via `python _tools/index.py <cluster>`

## Check
`python _tools/links.py` passes and every `verified` card's citations still point at the symbols they claim.
