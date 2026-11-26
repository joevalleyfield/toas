# TOAS Task Intake

Drop incoming work here as a short Markdown note with the intent, context,
and any source links. Notes stay on this machine and are ignored by version
control. This README is the tracked entry point.

During triage, the PM reads the notes alongside the workboard, open tasks,
and relevant landed changes, then records a disposition.

- **Accept** by creating a normal task in `tasks/open/` or updating the task
  that already owns the work. Carry over the source context, sync the
  workboard, and commit the durable task change. Remove the local note once
  the tracked task preserves the handoff.
- **Defer** by recording the reason or reconsideration trigger on the local
  note.
- **Decline** by recording the reason on the local note or in the originating
  handoff. A note can be removed once the reason is recorded elsewhere.

See [the task workflow](../README.md) for task metadata and queue conventions.
