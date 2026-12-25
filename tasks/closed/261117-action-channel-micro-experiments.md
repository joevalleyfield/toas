Filed as: 261117-action-channel-micro-experiments
FKA:
AKA: native XML steering; language-fence indoctrination; endpoint parser probes
Legacy index:

keywords: tooling, investigation, active, contract, native, ingress, harness
Parent: `260803-tool-intent-ingress-separation`
Related: `260803-language-exec-fenced-block-lane`; `181`; `170`

# Action-channel and endpoint-client micro-experiments

Status: Completed 2026-11-17

Disposition 2026-12-25: Harvested the durable findings into
`docs/experiments/261117-action-channels.md` and retired the standalone
421-file `codex/action-channel-experiments` capture branch.

## Objective

Measure whether the configured local model can choose and switch between
native tool calls and executable/structured fences, and determine which
response structures the endpoint, Python OpenAI SDK, and TOAS preserve.

## Evidence & Harvested Summary

- Captured 134 live chat generations and 6 raw completions against
  `Qwen3.8-27B-Q8_0.gguf` on `llama.cpp` `b9740-75f460ac2`.
- Explicit literal fence specimens succeeded in 16/16 fence probes; all 8
  bounded `native-auto` channel switches succeeded (including simulated error
  histories).
- `tool_choice: "none"` retained native `# Tools` / `<tool_call>` XML teaching
  in the rendered server template; quoted native XML was unsafe as literal data
  under `tool_choice: "auto"`.
- SDK decoding preserved all 35 native-call responses; the pre-fix TOAS OpenAI
  driver lost them (subsequently fixed on `main`).
- Durable findings and remaining open questions are recorded in
  `docs/experiments/261117-action-channels.md`.
