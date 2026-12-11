Filed as: 261210-spill-contract-prompt-sentence
FKA:
AKA: spill prose in prompts
Legacy index:

keywords: docs, surface, contract, usability, follow-on
Parent: `261210-declared-output-bounds-parent`
Blocked by: `261210-fence-bound-token-parser`

# One-sentence spill contract in every lane's prompt

Status: OPEN; follow-on, blocked until the runtime behavior ships

Add the parent's draft sentence (inline limit, `max_lines` / `max_bytes`,
prefer declaring over piping to `tail`) to the prompt for every tool lane
(JSON, YAML, fence, native). Advertise only after the runtime contract is
real, as the fenced-lane task requires. Wording is for alignment, not style.

## Acceptance

- The sentence appears in each lane's rendered prompt (`toas prompt ...`),
  inspected end to end.
