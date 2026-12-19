Filed as: 261219-bootstrap-prompt-trailing-separator
FKA:
AKA: bootstrap self-delimiting prompt
Legacy index:

keywords: projection, implementation, active, usability, transcript

# Self-delimit Session-Start Bootstrap Prompts

## Intent

The first operator request must be visibly separate from the bootstrap prompt when adjacent user turns coalesce. In the 2026-12-19 transcript-tree walkthrough, `/prompt code-fences` left the opening task under `### TOAS INTENTION TAIL` in `llm-input --envelope`.

Render session-start templates with a final Markdown `---` boundary after all prompt instructions. Preserve ordinary prompt fragments and user-turn coalescing. Verify the direct prompt CLI and the adopted bootstrap in model-input preview.
