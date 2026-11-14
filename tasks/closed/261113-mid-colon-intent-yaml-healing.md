Filed as: 261113-mid-colon-intent-yaml-healing
FKA:
AKA: mid-colon intent heal; unquoted intent colon recovery; phrase colon yaml salvage
Legacy index:

keywords: runtime, implementation, follow-on, correctness, contract, yaml, extraction, frontier, healing
Parent:
Depends on: `261111-yaml-action-block-misfire-auto-heal`, `261030-post-generation-yaml-canonicalization`
Blocks:
Blocked by:
Related: `261030-yaml-replace-block-indent-healing`, `261030-post-generation-yaml-canonicalization`

# Heal unquoted intent values with a mid-value colon

Status: CLOSED 2026-11-13; heal unquoted intent values with a mid-value colon at the extraction and birth healing seams

## Problem

Lightweight models frequently emit an `intent` (or `intention`) as an unquoted
plain scalar that contains a colon mid-phrase, e.g.:

```
intent: Fix this: it's broke
```

YAML reads `Fix this:` as a nested mapping key, then `it's broke` as
trailing junk, so strict parsing fails. The current healing layers
(`heal_candidate_yaml` in `src/toas/runtime/yaml_healing.py`, and
`heal_assistant_completion` which reuses it) are line-oriented re-indenters;
they never inspect or re-quote scalar *values*, so they return `None` for this
shape and the extractor reports:

```
[ERROR] callable-looking assistant block is not valid YAML for extraction
1. yaml parse error at line N, column M near `- operation: ...`
```

This was isolated and confirmed by reproduction (a single otherwise-valid
list item whose only flaw is the mid-value colon in `intent` is rejected).

## Scope (deliberately minimal)

Heal **only** the following shape, and only when the block already fails strict
YAML parsing:

- The value is an unquoted scalar belonging to the `intent` / `intention` key.
- The value contains a **mid-value** colon: a `:` followed by a non-space
  character (a phrase colon, not the `key: value` mapping separator).
- A **trailing** colon (a `:` at the value's end) is **not** healed. It is a
  different malformation (the model may have meant a nested mapping or a block
  scalar) and is left untouched.

The fix is to wrap that single value in double quotes (escaping any embedded
`"`). No other value is re-quoted. No block-scalar or multi-line handling.
No general scalar-quoting pass.

## Contract

- `heal_candidate_yaml` gains one recovery step: when the re-indented block
  still fails `yaml.safe_load`, detect the single unquoted `intent`/`intention`
  value with a mid-value colon, re-quote it, and re-validate. Return the healed
  text only if the result parses and `normalize_tool_plan` yields a valid plan;
  otherwise return `None`. The existing "never guess / return None when unhealable"
  invariant is preserved.
- Well-formed intent values (colon-free, or already quoted) pass through
  byte-identical — this step only fires on a parse failure.
- `heal_assistant_completion` needs no structural change: it reuses
  `heal_candidate_yaml` and its `_validate_healed_yaml` gate, so the recovery
  propagates to birth-time canonicalization automatically.

## Acceptance Criteria

1. A minimal callable block whose only flaw is `intent: <phrase with a mid colon>`
   is healed by `heal_candidate_yaml` to valid YAML with the intent value
   double-quoted and the rest byte-identical.
2. `extract_frontier_assistant_candidates` recovers such a fenced block into a
   `tool_plan` candidate with no skip.
3. A trailing-colon intent value (`intent: <phrase ending with a colon>`) is
   **not** healed — `heal_candidate_yaml` returns `None` for it.
4. A colon-free intent value and an already-quoted intent value pass through
   unchanged (byte-identical) — no spurious re-quoting.
5. `toas step` run against the repro block executes the operation (operator
   perspective: the recovered intent text is the phrase, not a parse error).
6. Targeted and full suite pass at 100.00% statement coverage.

## Verification

- Red/green: add the failing test(s) first, then the minimal `heal_candidate_yaml`
  change, then refactor while green.
- Run the actual `toas step` / extractor on the repro and inspect the recovered
  intent before closing (mechanical coverage is necessary, not sufficient).
- Confirm no other value shape is re-quoted by the new step.
