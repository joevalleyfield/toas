# Alternate Spine Experiment Notes (AsciiDoc vs. rST)

Date: 2026-12-19  
Status: Exploratory trial (not pursuing a production spine change yet; parked here for occasional follow-up)

## Motivation

Markdown's `## TOAS:*` headings and ```` ``` ```` code fences collide naturally with tool output and quoted Markdown. This trial tested how two models—local `qwen4` (`Qwen 4 A3B Q8_K_XL` via `llama-server`) and hosted `gemini-helium` (`gemini-4-helium` via `gemini-rest`)—respond to an **AsciiDoc** spine and a **reStructuredText (rST)** spine across both `chat_messages` and `single_user_blob` transports.

## Spine Shapes Tested

### AsciiDoc (`:toas-spine: asciidoc/v1`)
- Turn boundaries: `== TOAS:SYSTEM`, `== TOAS:USER`, `== TOAS:ASSISTANT`, `=== RESULT`
- Action blocks: `[source,yaml]` + `----`
- Inert tool output: `[.inert,kind=file,...]` + `....` literal block (column 0, unindented)
- Intention tail: `[.intention-tail]` + `....` with `*` / `**` / `***`

### reStructuredText (`:toas-spine: rst/v1`)
- Turn boundaries: underlined headings (`TOAS:SYSTEM\n===========`, `TOAS:USER\n=========`, `TOAS:ASSISTANT\n==============`, `RESULT\n------`)
- Action blocks: indentation-scoped `.. code-block:: yaml` (3-space indent, no closing delimiter)
- Inert tool output: `.. code-block:: text` with `:class: inert` and `:name: ib_...` (3-space indent)
- Intention tail: `.. container:: intention-tail`

## Probe Sequence

- **Turn 1 (discovery):** Ask the model to inspect role and channel marker definitions in `src/toas/transcript.py` (expects a YAML action block).
- **Turn 2 (hostile Markdown synthesis):** Return real `src/toas/transcript.py:1-58` (packed with `## TOAS:`, `### TOAS:`, and ```` ``` ```` regexes) inside `RESULT`, and ask for a breakdown of Markdown assumptions, a Python `SpineSyntax` dataclass sketch, and a Markdown fence-collision example.

## Findings

| Experiment | `gemini-helium` (`chat_messages`) | `gemini-helium` (`single_user_blob`) | `qwen4` (`chat_messages`) | `qwen4` (`single_user_blob`) |
| --- | --- | --- | --- | --- |
| **AsciiDoc (explicit rules)** | Pure AsciiDoc (0 MD relapses) | Pure AsciiDoc (0 MD relapses; used 6-dot `......` to nest `....`) | Pure AsciiDoc (0 MD relapses; dropped tail on T1 only) | Pure AsciiDoc (only 2 inline `**bold**` spans; verbose) |
| **AsciiDoc (implicit / no-nag)** | **Full MD relapse** (`###`, `**bold**`, ```` ``` ````) | **Pure AsciiDoc** (self-entrained) | **Full MD relapse** (`##`, `**bold**`, ```` ``` ````) | **Mixed** (held `===` and `....`, relapsed to ```` ```python ```` & `**bold**`) |
| **rST (explicit rules)** | Flawless (82/60 `` `` `` spans, 0 broken underlines, valid YAML/Python) | Flawless | Valid indented `.. code-block::`, but **6 broken/short underlines** | Valid indented `.. code-block::`, but **14 broken/short underlines** |

### Key Takeaways

1. **AsciiDoc beat rST on local-model reliability and ergonomics:** Both models handled rST's indentation-scoped `.. code-block::` directives without Markdown fence relapses and produced valid dedented YAML. However, `qwen4` repeatedly mangled rST's two-line underlined headings (e.g. 15-char `~~~~~~~~~~~~~~~` under a 34-char heading, or a blank line before `^^`). AsciiDoc avoids underline-length counting, keeps single-line turn markers and unindented column-0 payloads, and shares single-backtick inline code with Markdown.
2. **Built-in chat templates do not use Markdown for turn markers:** Verified from `qwen4` `/props`, turns use out-of-band ChatML control tokens (`<|im_start|>role\n...<|im_end|>`, tokenized with `allow_special=false`). Markdown relapse in `chat_messages` comes from assistant-turn post-training priors, not template markers.
3. **Transport framing governs self-entrainment:** Under `chat_messages`, the outer document spine is stripped into JSON roles, so explicit spine rules in `SYSTEM` are load-bearing—few-shot YAML and intention-tail blocks alone do not prevent Markdown relapse on prose headings or Python code blocks. Under `single_user_blob`, the visible AsciiDoc document spine self-entrains strongly (`gemini-helium` held 100% AsciiDoc with zero format rules; `qwen4` held `===` and `....` structure and only drifted on Python fencing and `**bold**`).

## Ideas for Occasional Follow-Up

- **Real edit turn (`replace_block`) in AsciiDoc:** Edit indented Python code inside `[source,yaml]` + `----`, plus a target file that itself contains `----` or `....` lines.
- **Multi-turn drift in `chat_messages`:** Step 5–6 turns to check whether explicit AsciiDoc rules stay sticky as `== TOAS:SYSTEM` recedes.
- **Cross-model check:** Re-run the Turn 2 explicit/implicit probes on additional local or hosted models as they come online.
