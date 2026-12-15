Filed as: 261214-align-readme-vision-capabilities-split
FKA:
AKA: README workflow focus, vision command inventory removal, doc boundary demo
Legacy index:

keywords: docs, governance, maintainability

# Re-sharpen README.md, docs/vision.md, and docs/capabilities.md boundaries

## Summary

Demonstrated the intended top-level documentation split so recurring 5-hour
PM-engineering cycles maintain it instead of appending reference bloat to
`README.md`:

- Removed the stale 8-command `Current commands:` list from `docs/vision.md`
  and pointed to `docs/capabilities.md`.
- Folded missing shipped CLI/fence/lane/offline/Vim reference items from
  `README.md` into `docs/capabilities.md`.
- Trimmed `README.md` from 868 lines to ~180 lines focused on everyday operator
  workflows and quick start, with a `## Key Docs` ownership table.
- Recorded the explicit doc boundary in `docs/pm-engineering-cycle.md`.

## Release Note

Re-aligned `README.md`, `docs/vision.md`, and `docs/capabilities.md` so the README stays a concise workflow guide, `vision.md` stays conceptual, and `capabilities.md` owns the full CLI and runtime reference.
