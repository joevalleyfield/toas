# Action-Channel Micro-Experiments — Harvested Notes (2026-11-17)

Harvested on **2026-12-25** from the standalone `codex/action-channel-experiments`
branch (134 live chat captures and 6 raw `/completion` probes against
`llama.cpp` `b9740-75f460ac2` serving `Qwen3.8-27B-Q8_0.gguf`). The 421-file
raw capture tree was retired after extracting the durable protocol findings
below.

## Durable Protocol Findings

1. **`tool_choice: "none"` does not remove native-tool template priming on `llama.cpp`.**
   - `/apply-template` produced **byte-identical prompts** for
     `tool_choice: "auto"` and `tool_choice: "none"`, keeping the server's
     `# Tools` and `<tool_call><function=...><parameter=...>` XML instructions
     ahead of the caller's system prompt.
   - Under `tool_choice: "none"`, the model still emitted `<tool_call>` XML as
     raw text in `message.content`.
   - **Operational rule:** Omitting `tools` entirely is the only clean off
     switch. Never assume `tool_choice: "none"` is equivalent to omitting tool
     definitions (for example, to keep prompt-cache prefixes warm or suppress
     tool calls on a single turn).

2. **Quoted native XML is unsafe as literal data under `tool_choice: "auto"`.**
   - Asking the model to copy `<tool_call><function=...>` literally — even when
     explicitly wrapped in a ` ```xml ` Markdown fence — caused the model to
     drop the fence and emit a live structured `tool_calls` invocation (2/2).
   - JSON-shaped payloads inside `<tool_call>` similarly triggered native call
     extraction.
   - **Operational rule:** Any session running with native tools advertised
     (`tool_choice: "auto"`) that quotes or edits `<tool_call>` XML/JSON
     specimens (e.g., debugging TOAS prompts or transcripts) carries a
     parser/model hijacking hazard.

3. **Literal opening-fence specimens beat prose instructions.**
   - Prose-only requests for executable Bash/Python fences failed (`0/8`,
     typically omitting `exec` or routing Python source into a native tool
     argument).
   - Adding a literal specimen including the complete opening fence went
     `16/16` across Bash, Python, YAML, and JSON (both with and without native
     tool definitions).

4. **Mixed textual + native outputs occur under pressure.**
   - Under `tool_choice: "required"` with conflicting text-fence instructions,
     6/10 responses carried **both** a structured `tool_calls` payload and a
     textual Bash/YAML/JSON fence in `message.content`. Ingress arbitration
     must treat mixed outputs explicitly.

5. **Trust response `model`, not requested model alias.**
   - `llama.cpp` silently accepted the requested alias `qwen3.5-35b-a3b` while
     serving `Qwen3.8-27B-Q8_0.gguf`. Telemetry and provenance should record
     the response-reported model identity.

## Status on `main` as of 2026-12-25

- **Already internalized:**
  - Native `tool_calls` preservation across `openai`, `openai-responses`, and
    `gemini-rest` (no longer lost to empty-content errors or
    `reasoning_fallback`).
  - Omitting `tools` when native tools are disabled
    (`src/toas/runtime/native_tool_advertisement.py`).
  - Explicit literal fence specimens in protocol/entrainment prompts.
  - Explicit mixed-lane ingress arbitration.
- **Still untested / open if re-probed later:**
  - Long-context reversion and channel-switching reliability over real
    multi-turn repo transcripts with genuine tool results (all 8 short-history
    native ↔ Bash/YAML switches succeeded in the Nov 17 micro-study, including
    after simulated errors, but long sessions were out of scope).
  - Thinking vs. no-thinking reliability under explicit fence teaching.
