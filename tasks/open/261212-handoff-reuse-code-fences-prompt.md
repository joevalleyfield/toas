# Determine how to carry source prompt choice across handoff

Filed as: 261212-handoff-reuse-code-fences-prompt
FKA:
AKA: successor code-fences seed, handoff prompt reuse
Legacy index:
keywords: runtime, investigation, inception, usability, handoff, prompts

Related: `261211-deliberate-handoff-restoration-and-user-toas-md`

The operator reports that a handoff from a code-fences session loses its
code-fence guidance and requires reseeding the successor. Reproduction is
pending. The [continuation documentation](../../docs/compaction-projections.md)
says the successor starts with the configured seed, so the report may expose a
gap between source-prompt continuity and current configuration semantics.

Compare the source and successor system turns and model-facing projections
after adopting a handoff from an explicitly seeded code-fences session.
Repeat with the workspace seed configured to code-fences. Determine whether
the configured seed is dropped or the successor applies it as documented.
If configuration works, establish how source prompt identity should interact
with an explicit successor seed before proposing a behavior change.
