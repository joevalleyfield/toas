Filed as: 261127-share-advertisement-lane
FKA:
AKA: shared prompt and wire advertisement selection
Legacy index:

keywords: config, implementation, active, prompts, native
Parent: `260803-tool-intent-ingress-separation`

# Share the advertisement lane across prompt and request

Use one explicit capability advertisement selector for text-callable, native,
and conversation-only operation. Reuse the role and conversation guidance
across lanes and keep tool instructions in lane-specific prompt blocks.
Preserve existing prompt and wire behavior when the selector is omitted.

An explicit native selection with no compatible transport or visible schema
reports an operator error. Acceptance, execution, state packets, and already
authored prompt text retain their existing semantics.

Verify rendered prompts and actual request fields, including the missing
native prerequisites and compatibility paths.
