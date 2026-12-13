# Map schema

Closed node types: `object` (noun card in `objects/<cluster>/`), `process` (verb card in `processes/`).

Object card frontmatter: `type: object`, `cluster`, `universe` (`live`/`leftover`/`ghost`), `status` (`stub`/`verified`/`stale`), `entity` (owning file path).

Required sections, in order: one-sentence summary, Why this shape, Shape with Citations, Connected to (owns / owned-by / joins / looks-like-but-is-not), If you change this (Hits / Does not hit), Surfaces, See.

Process card frontmatter: `type: process`, `status`, `consumes` (object card paths), `produces` (object card paths).

Required sections: one-sentence summary, Input -> Movement -> Output, Why this shape, Steps with citations, If you change this, Surfaces, See.

`status: verified` requires citations that were re-checked against source at write time. Generated `_index.md` files are never hand-edited.
