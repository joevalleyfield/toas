Filed as: 261215-settled-claims-and-frontier-pinned-invariants
FKA:
AKA: settled claims and frontier-pinned invariants
Legacy index:

keywords: inception, feature, projection, state, intent, claims

Related: `260823-intent-tail-focus-trace`; `261111-state-transition-fluidity`

# Settled claims and frontier-pinned invariants

## Intent

Keep operator-confirmed conventions and settled claims durable across dense sessions, starting with an expanded intent trailer and graduating to delta-based branch-folded claims projected near the frontier.

## Context & Motivation

During dense analytical sessions (for example, `awk` scripts over windows of dense
CSV comparing datasets with different coordinate conventions), settled invariants
established early in the transcript get buried under tool output. Even frontier
models then regress to naive readings of raw column labels or jump to conclusions
that contradict already-settled transforms.

Full `/state` mode solves drift by replacing chat history with a structured state
object, but is too heavy when exploratory work still needs ordinary conversational
stepping. This task captures the lightweight middle ground between the intent
trailer and `state-step`:

1. **Stage 1 (prompt-only experiment, zero runtime code):** Expand the per-turn
   intent trailer schema with `settled:` (operator-confirmed conventions/claims
   carried forward verbatim) alongside `intent:` and `open:` (tentative
   hypotheses). Test in real sessions after updating to current auto-spill
   behavior to see what schema sticks and where models drop or paraphrase
   `settled:` items.
2. **Stage 2 (mechanical delta-based durability, if Stage 1 earns its keep):**
   Store claim mutations as durable branch-scoped deltas (`add` / `replace` /
   `retire`) entered by either operator or model, with explicit provenance
   (`operator` vs. `model`). TOAS folds active claims along the branch and
   projects them near the frontier on every inference, so settled claims remain
   durable until explicitly swapped—without requiring full `/state` mode or
   relying on the model to re-copy them verbatim each turn.

## In Scope

- [x] Stage 1: Try the expanded `intent / settled / open` prompt trailer on a
      real multi-turn data-analysis session and record where drift still occurs.
- [x] Stage 2 operator slice: Step explicit controls to pin, correct, and retire
      operator-confirmed claims in ordinary conversations.
- [x] Stage 2 model-attributed claims & projection control (operator-confirmed,
      2026-12-18): Preserve explicit claim attribution (`operator` vs `model`),
      allow models to emit `model`-attributed claims without overwriting or
      promoting `operator` claims, let the operator drop (`/claim retire`) or
      promote model claims, and govern which claim provenance tiers enter
      `llm-input` via an explicit projection setting (e.g. `off` | `operator` |
      `all`). Do not close as operator-only.

## Out of Scope

- Replacing full `/state` episodes or rewriting `state-step` projection matrices.
- Automated NLP fact-checking of arbitrary assistant prose.

## Acceptance Criteria

1. [x] Stage 1 prompt experiment is exercised on a real session and the observed
   schema/drift evidence is recorded here before opening implementation slices.
2. [x] Settled claims survive branch folding and projection without model
   re-emission, and model hypotheses cannot overwrite them.

## Stage 1 Trial Results (2026-12-16)

Controlled 4-turn live trial via `toas step` (`TOAS_RPC_MODE=off`, default `spill` `80 lines / 4000 bytes`, `thinking_mode = "disabled"`) against `Qwen 4 A3B Q8_K_XL` (`http://localhost:8081/v1`, server defaults `temperature = 1.0`, `top_k = 20`, `top_p = 0.95`, `min_p = 0.05`; note the prompt's `:8080` target was down, while `qwen4` ran on `:8081`). Both arms reconciled a 206-row `dataset_a.csv` (omitting `ST-131`–`ST-144`) against a 220-row `dataset_b.csv` with swapped/negated/offset coordinates and `ST-136`–`ST-138` hidden past spill previews, with no runtime code changes.

| Metric | Arm A: Baseline (`intention-tail_v1`) | Arm B: Candidate (`intent`/`settled`/`open`) |
| --- | --- | --- |
| Steps / messages / `events.jsonl` | 16 steps / 26 msgs / 53 records | 20 steps / 42 msgs / 85 records |
| Genuine auto-spills (`Output exceeded threshold`) | 3 blocks (`221`, `207`, `152` lines; `8–13 KB`) | 8 blocks across 5 tool results (`151–221` lines; `1–11 KB`) |
| Operator-confirmed transform verbatim survival | Dropped datum/ignore clause in Turn 2 (`Asst #6`), softened in Turn 3 (`Asst #9`), **dropped completely in Turn 4** (`Asst #10`) | Copied 100% verbatim across all 10 post-confirm assistant turns (`Asst #3`–`#12`) |
| Turn 4 conversion (`ST-136`, `ST-137`, `ST-138`) | Accurate (`(-34.80, 37.75)`, `(51.20, -3.50)`, `(-19.75, 26.60)`), though prose doubted datum offset | Accurate (`(-34.80, 37.75)`, `(51.20, -3.50)`, `(-19.75, 26.60)`) |
| Unauthorized `settled:` promotion | N/A | **Failed in Turn 1 (`Asst #2`)**: promoted unconfirmed 5-row match into `settled:` and carried it through Turn 4 |
| Trailer syntax & `toas llm-input` size | Clean `md` bullet tail; `57,257` chars | Dropped ```md fence, emitted `<br>` on 6/12 msgs; `67,045` chars (`+17%`) |

**Key conclusion:** Stage 1 (`settled:` trailer) **prevents post-spill dropping/paraphrasing once confirmed**, and did not collide with `extraction.yaml_position = "tail"` when fenced/emitted without ` ```yaml `. However, a prompt-only trailer **does not enforce authority** (the model self-promoted an unconfirmed claim into `settled:` on Turn 1) and imposes a brittle per-turn re-copy tax (`+9.8 KB` across 12 messages). **Stage 2 is warranted.**

Scratch captures (untracked): `/Users/tim/.gemini/antigravity/brain/e95e50df-013d-4f48-86e8-7a8da2bc202e/scratch/settled-claims-trial/` (`arm_a_baseline/`, `arm_b_candidate/`, `setup_trial.py`, `run_arm.py`).

## Stage 2 Operator Controls

`/claim set <id> "<text>"` and `/claim retire <id>`, stepped from a
`TOAS:CONTROL` turn, append operator-authority `claim_delta` records tied to
the exact adopted control message. A repeated set with the same ID replaces
the active text. The branch fold replays its adopted controls in lineage order.
Earlier history retains its original bytes, and automatic rotation carries
the active branch's deltas into the next hot journal.

Live ordinary generation and `toas llm-input --envelope` place a single
operator-confirmed block after the final user message's content, where
coalesced shell and spill output cannot bury it. Native tool responses retain
their correlation and project claims immediately after the response batch.
Assistant prose and USER slash commands cannot write the durable record.

Verified through ordinary CLI steps against a loopback request capture. A
400-line shell result spilled, and the following request and read-only
envelope showed the active claim after the question. Correction, retirement,
and two sibling branches each produced the expected claim state without
editing earlier journal bytes. A separate 1 MB automatic rollover preserved
the original sealed bytes and carried the selected branch's delta into a
fresh-process request. In a live Qwen 4 A3B Q8_K_XL smoke, the model answered
`7` under the confirmed `E - 1000` rule and `1021` after the operator changed
the rule to `W + 1000`. A native tool round-trip regression test verifies
that both tool results and their call IDs precede the claim block.

The operator workflow is implemented. Durable model proposals remain contingent
on an observed need. Successor-session handoff and structured state episodes
have their own projection contracts and are outside this slice.

## Stage 2 Model-Attributed Claims & Projection Control

- **Model tool (`claim`)**: Registered in `src/toas/tools.py` and advertised in
  core capabilities (`src/toas/capability_prompts.py`,
  `src/toas/tools_cluster/capability_help_ops.py`,
  `src/toas/prompts/session-start/templates/pragmatic-default_v2.golden.md`).
  Accepts `action` (`set` | `retire`), `claim_id`, and `text` (for `set`). Tool
  calls always record `authority = "model"`, reject explicit `authority`
  arguments, and fail cleanly when attempting to overwrite or retire an
  `operator`-confirmed claim or retire an absent claim.
- **Branch-scoped anchoring & defense-in-depth**: `step_result_runtime.py`
  persists `claim_delta` records from both `TOAS:CONTROL` `/claim` results and
  succeeded `claim` tool results anchored to `source_message_id` (including the
  assistant frontier message). `fold_settled_claims` folds deltas across all
  branch message IDs (`control`, `assistant`, `user`) in lineage order and
  enforces that `model` deltas never overwrite or retire `operator` claims.
- **Operator controls (`/claim set`, `/claim retire`, `/claim promote`)**:
  `handle_claim_command` in `src/toas/runtime/settled_claims.py` supports
  promoting active `model` claims to `operator` authority (`action="promote"`),
  retiring active `operator` or `model` claims, and reporting missing or
  already-operator IDs cleanly without writing spurious records.
- **Projection gate (`prompt.settled_claims`)**: Added `prompt.settled_claims`
  (`off` | `operator` | `all`, default `operator`) to `PromptPolicy` and
  `defaults.toml` (`PromptPolicy.__post_init__` validates choices). Both
  `toas llm-input --envelope` and live generation share
  `_project_invocation_messages` -> `project_settled_claims`, keeping
  `operator` claims under `Operator-confirmed claims for this branch` and
  unconfirmed `model` claims under a separate
  `Model-proposed claims for this branch (unconfirmed)` block when `all` is
  enabled.

## Release Note

Added durable `model`-attributed branch claims via the core `claim` tool, operator `/claim promote <id>` and `/claim retire <id>` controls, and the `prompt.settled_claims` (`off` | `operator` | `all`) projection setting governing both live model calls and `toas llm-input --envelope`.
