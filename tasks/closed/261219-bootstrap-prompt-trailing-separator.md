Filed as: 261219-bootstrap-prompt-trailing-separator
FKA:
AKA: bootstrap self-delimiting prompt
Legacy index:

keywords: projection, implementation, historical, usability, transcript

# Self-delimit Session-Start Bootstrap Prompts

## Intent

The first operator request must be visibly separate from the bootstrap prompt when adjacent user turns coalesce. In the 2026-12-19 transcript-tree walkthrough, `/prompt code-fences` left the opening task under `### TOAS INTENTION TAIL` in `llm-input --envelope`.

Render session-start templates with a final Markdown `---` boundary after all prompt instructions. Preserve ordinary prompt fragments and user-turn coalescing. Verify the direct prompt CLI and the adopted bootstrap in model-input preview.

## Delivered

The composed prompt now ends with `---` only for `session-start/templates/`, after all sections and explicit constraints. Library fragments, transcript parsing, and adjacent-user merging retain their existing behavior.

Verified fresh `toas prompt default`, `toas prompt code-fences`, and automatic empty-transcript bootstrap. In the adopted `/prompt code-fences` workflow, a separate user request projected into the same model-input user message as before, but its final lines now read `...response itself.\n\n---\n\nInspect README without editing.` The preview left both transcript and journal byte-identical. All three available named templates and constraint override are covered.

Full `scripts/check.sh` in a clean Jujutsu workspace passed (5370 tests, 47 skipped, 100% coverage, 17 acceptance, timing, Ruff, mypy, workboard and metric ratchet). A primary checkout attempt had three unrelated envelope failures because its local config selected unavailable target `qwen38`; all passed in the clean workspace.

## Release Note

Session-start bootstrap prompts now end at a visible Markdown boundary, keeping the first operator request distinct from the prompt instructions even when adjacent user turns coalesce.
