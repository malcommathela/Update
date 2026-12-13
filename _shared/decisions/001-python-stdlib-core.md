# ADR 001 - Python standard library core

Status: accepted. Date: 2026-12-13.

The core is a Python >=3.11 package using only the standard library (`urllib`, `tomllib`, `zoneinfo`, `subprocess` argv execution). No runtime dependencies means any harness that can run `python -m update` can run Update, and installation never needs network access to a package index. Dev tools (ruff, mypy, pytest) are optional extras used only by CI.
