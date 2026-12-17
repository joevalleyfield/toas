Filed as: 261213-effort-behavioral-effect-unmeasured
FKA:
AKA: measure whether effort level changes model output
Legacy index:

keywords: active, investigation, effort, endpoints, reasoning, measurement

Parent: `261209-model-effort-configuration`

# Measure whether effort level changes model output

## Intent

Both low and high returned 200 and were accepted by the active endpoint, and an operator setting low observed no reasoning change on a single turn. Acceptance is not behavioral effect. This needs a measurement method rather than a code change, which is why it is separate from the other two.

## Context & Motivation

Effort reaches the wire and is accepted, and nothing yet shows it does anything.
Both `low` and `high` returned HTTP 200 on the endpoint in use and both were
accepted. An operator who set `low` observed no reasoning change on a single turn.

That observation is consistent with a weak template mapping, but one turn is not
evidence of one. Acceptance is not behavioral effect, and 261209 recorded the gap
without resolving it: "An operator who set `low` observed no reasoning change on a
single turn, which is consistent with a weak template mapping but is not evidence of
one."

This is the only one of the three effort follow-ons that needs a measurement method
rather than a code change, which is why it is separate. Its output feeds
[261213-per-endpoint-generation-knob-mapping](../closed/261213-per-endpoint-generation-knob-mapping.md),
which is the task that holds per-endpoint accepted values.

## In Scope

- [x] A repeatable comparison of effort levels on the same prompt, runnable by
      another operator without reconstruction.
- [x] Measure reasoning output, not status codes: trace length, trace content, or
      another observable that distinguishes levels.
- [x] Determine whether the endpoint in use actually maps the effort attribute
      through to its template, or accepts and discards it.
- [x] State, per logical value, whether observable effect exists on that endpoint.

## Out of Scope

- Fixing an endpoint template. Findings only.
- Implementing the mapping layer.
- General benchmarking across endpoints or models beyond what establishes effect for
  the endpoint in use.
- Treating HTTP 200 or config acceptance as evidence of effect.

## Acceptance Criteria

1. A documented command produces comparable outputs for `unset`, `low`, and `high`
   without manual reconstruction between runs.
2. Effect is measured and attached as evidence, not inferred from status codes.
3. The task records, per logical value, whether effect is observable on the endpoint
   in use.
4. If a level has no observable effect, the task says so explicitly rather than
   leaving acceptance as a proxy for effect.
5. Findings are recorded in this task and linked from the mapping follow-on so the
   accepted-value table does not depend on a guess.

## Findings & Evidence (2026-12-17)

### Target Measured

- Endpoint: `http://localhost:8081/v1` (`llama.cpp` server)
- Model: `Qwen 4 A3B Q8_K_XL` (`Qwen4-35B-A3B-UD-Q8_K_XL-00001-of-00002.gguf`)
- Server default sampling (`/props`): `temperature = 1.0`, `top_p = 0.95`, `top_k = 20`, `min_p = 0.05`
- TOAS harness settings: `thinking_mode = "enabled"`, `cache_prompt = false`, `TOAS_RPC_MODE=off`, `TOAS_LLM_TRACE=full`, isolated `HOME`/`XDG_CONFIG_HOME` in a temporary directory outside the repo.

### Template Passthrough Verdict

**Verified: the endpoint maps `reasoning_effort` through to its Jinja chat template; it does not accept and discard it.**

1. **Live chat template (`/props`)**: The server's Qwen 4 Jinja template validates `reasoning_effort` against `('xhigh', 'high', 'low', 'off')`, resolves `effort = reasoning_effort if reasoning_effort is not none else 'high'` (when `enable_thinking` is `none` or `true`), injects `<|im_start|>system\nReasoning effort is set to <effort>.<|im_end|>\n`, and for `effort == 'off'` closes `<think></think>` immediately in the generation prompt.
2. **Server & template rejection checks**:
   - Sending `"reasoning_effort": "medium"` returns HTTP 400 (`reasoning_effort "medium" is not supported by the chat template, supported levels: low, high, xhigh`).
   - Sending `"reasoning_effort"` in `{"low", "high", "xhigh"}` with TOAS's default `thinking_mode = "disabled"` (which emits `chat_template_kwargs.enable_thinking = false`) returns HTTP 500 directly from the Jinja template's conflict guard (`Conflicting thinking settings: enable_thinking=false with reasoning_effort=<level>`). **`thinking_mode = "enabled"` is therefore required on this target for any non-`off` effort level.**
3. **Deterministic (`temperature = 0`) template-passthrough probe** (prompt: *"Quote verbatim the exact sentence in the system message that mentions reasoning effort. Output ONLY that sentence."*):
   - `unset`: `prompt_tokens = 42`, `completion_tokens = 89`, `reasoning_content = 359 chars`, output `'Reasoning effort is set to high.'`
   - `high`: `prompt_tokens = 42`, `completion_tokens = 89`, `reasoning_content = 359 chars`, output `'Reasoning effort is set to high.'` (**bit-for-bit identical to `unset`**)
   - `low`: `prompt_tokens = 42`, `completion_tokens = 124`, `reasoning_content = 341 chars`, distinct output (diverged from `high`/`unset`)
   - `xhigh`: `prompt_tokens = 43` (+1 token because `xhigh` tokenizes to 2 tokens), `completion_tokens = 552`, `reasoning_content = 2500 chars`, output `'Reasoning effort is set to xhigh.'`
   - `off`: `prompt_tokens = 43` (+1 token for pre-closed `</think>`), `completion_tokens = 14`, `reasoning_content = 0 chars`

### Per-Logical-Value Behavioral Measurement

Measured via `toas step --preview-request-pretty` (wire verification) followed by `toas step` with `TOAS_LLM_TRACE=full` across 3 prompts (`p1_train` arithmetic word problem, `p2_seating` 5-seat constraint puzzle, `p3_py_mutate` Python list-mutation trace) × 3 repeats = 9 trials per level (45 trials total), plus a single-trial hard combinatorics pilot (3×3 red/blue grid with no monochromatic 2×2 subgrid). Reasoning output is measured directly from `payload.response.reasoning_content` and `payload.duration_ms` in `.toas/events.jsonl`.

| Logical value | Wire payload (`--preview-request-pretty`) | Template `effort` | `has_rc` | `rc_chars` median (mean; min–max) | `rc_words` median (mean) | `duration_ms` median (mean) | Observable behavioral effect on this endpoint |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `unset` | omitted (`suppressed (unset)`) | `'high'` (default) | 9/9 | 554 (963; 419–2476) | 133 (208) | 10,575 (13,946) | **Baseline (no difference from `high`).** Template defaults `none` to `'high'`; deterministic output is bit-for-bit identical to `high`. |
| `low` | `sent as reasoning_effort='low'` | `'low'` | 9/9 | 655 (790; 358–1533) | 144 (156) | 9,831 (11,851) | **Modest, noisy reduction in reasoning volume; does NOT suppress thinking.** Mean `rc_chars` fell 11–18% vs `high`/`unset` (790 vs 891/963; mean words 156 vs 187/208). Clean separation on `p1_train` (all 3 `low` trials 358–384 < all `high` 471–480 and `unset` 419–511) and `p3_py_mutate` (median 915 vs 1,251/1,691), but high single-turn overlap on `p2_seating` (`low` hit 1,417 > max `high` 912) and the 3×3 grid pilot (`low` 7,698 vs `high` 5,020). This explains why an operator saw no obvious change on a single turn. |
| `high` | `sent as reasoning_effort='high'` | `'high'` | 9/9 | 742 (891; 471–1822) | 160 (187) | 11,096 (13,026) | **No observable effect relative to `unset`.** Explicit `high` renders the exact same system prompt as `unset`; observed mean/median differences vs `unset` are sampling variance (`temperature = 1.0`). |
| `off` *(endpoint dialect)* | `sent as reasoning_effort='off'` | `'off'` (`<think></think>`) | 0/9 | 0 (0; 0–0) | 0 (0) | 9,216 (10,135) | **Strong, deterministic effect.** Eliminates `reasoning_content` completely across 9/9 trials (and on the 3×3 grid pilot: 0 chars vs 5,020–11,997). |
| `xhigh` *(endpoint dialect)* | `sent as reasoning_effort='xhigh'` | `'xhigh'` | 9/9 | 580 (937; 399–2206) | 137 (196) | 9,295 (13,535) | **Weak/prompt-dependent effect vs `high`/`unset`.** Indistinguishable on easy/medium prompts (`p1_train`, `p2_seating`), but produced longer traces on heavier prompts (`p3_py_mutate` median 1,848 vs `high` 1,251; 3×3 grid pilot 11,997 chars / 104s vs `high` 5,020 chars / 44s). |

Per-prompt median `rc_chars` (`[r1, r2, r3]`):

- `p1_train`: `unset` 435 (`[511, 419, 435]`) | `low` 360 (`[360, 358, 384]`) | `high` 477 (`[477, 471, 480]`) | `off` 0 (`[0, 0, 0]`) | `xhigh` 475 (`[399, 475, 485]`)
- `p2_seating`: `unset` 554 (`[476, 803, 554]`) | `low` 655 (`[1417, 655, 582]`) | `high` 742 (`[742, 635, 912]`) | `off` 0 (`[0, 0, 0]`) | `xhigh` 580 (`[618, 528, 580]`)
- `p3_py_mutate`: `unset` 1,691 (`[2476, 1304, 1691]`) | `low` 915 (`[907, 1533, 915]`) | `high` 1,251 (`[1229, 1822, 1251]`) | `off` 0 (`[0, 0, 0]`) | `xhigh` 1,848 (`[1291, 2206, 1848]`)

### Repeatable Comparison Command

Run from the repository root against any live OpenAI-compatible endpoint (defaults to `http://localhost:8081/v1` and `Qwen 4 A3B Q8_K_XL`). It creates an isolated temporary directory, verifies the outbound wire outcome via `toas step --preview-request-pretty`, runs `toas step` with `TOAS_LLM_TRACE=full`, prints per-trial and summary reasoning metrics from `.toas/events.jsonl`, and cleans up the temporary directory:

```bash
uv run python - <<'PY'
import json, os, shutil, statistics, subprocess, tempfile
from pathlib import Path

BASE_URL = os.environ.get("EFFORT_BASE_URL", "http://localhost:8081/v1")
MODEL = os.environ.get("EFFORT_MODEL", "Qwen 4 A3B Q8_K_XL")
LEVELS = os.environ.get("EFFORT_LEVELS", "unset low high").split()
REPEATS = int(os.environ.get("EFFORT_REPEATS", "3"))
TOAS_BIN = shutil.which("toas") or "toas"

PROMPTS = [
    ("p1_train", "A train leaves Station A at 9:15 AM traveling at 72 km/h. Another train leaves Station B (300 km away) at 9:45 AM traveling toward Station A at 88 km/h. At what exact time do they meet, and how far from Station A? Give a concise final answer."),
    ("p2_seating", "Five people (A, B, C, D, E) sit in a row of 5 seats numbered 1 to 5. A is not at either end. B is immediately to the left of C. D is in seat 1 or seat 5. E is somewhere to the right of C, and A is immediately to the right of D. Determine the unique seating order from seat 1 to seat 5."),
    ("p3_py_mutate", "In Python, trace what happens if you execute:\nnums = [2, 4, 6, 8, 9, 10]\nfor x in nums:\n    if x % 2 == 0:\n        nums.remove(x)\nTrace each iteration's internal index and list state, and give the final value of nums."),
]

root = Path(tempfile.mkdtemp(prefix="toas-effort-probe-"))
(root / "home").mkdir(); (root / "xdg").mkdir()
rows = []
try:
    for r in range(1, REPEATS + 1):
        for pid, prompt in PROMPTS:
            for effort in LEVELS:
                d = root / f"{effort}_{pid}_r{r}"
                d.mkdir(parents=True, exist_ok=True)
                (d / "toas.toml").write_text(
                    f'[llm]\nprovider = "openai"\ntarget = "probe"\n\n'
                    f'[[llm.endpoints]]\nid = "local"\nprovider = "openai"\nbase_url = "{BASE_URL}"\n\n'
                    f'[llm.targets.probe]\nendpoint = "local"\nmodel = "{MODEL}"\n\n'
                    f'[llm.targets.probe.generation]\nthinking_mode = "enabled"\neffort = "{effort}"\ncache_prompt = false\n\n'
                    f'[llm.effort_mappings.local."{MODEL}"]\npath = "reasoning_effort"\n'
                    f'values = {{ off = "off", low = "low", high = "high", xhigh = "xhigh" }}\n',
                    encoding="utf-8",
                )
                s = d / "session.md"
                s.write_text(f"## TOAS:USER\n{prompt}\n", encoding="utf-8")
                env = {**os.environ, "HOME": str(root / "home"), "XDG_CONFIG_HOME": str(root / "xdg"),
                       "TOAS_LLM_API_KEY": "dummy", "TOAS_RPC_MODE": "off", "TOAS_LLM_TRACE": "full",
                       "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
                prev = json.loads(subprocess.check_output([TOAS_BIN, "step", "--session", str(s), "--preview-request-pretty"], cwd=d, env=env, text=True))
                subprocess.check_call([TOAS_BIN, "step", "--session", str(s)], cwd=d, env=env, stdout=subprocess.DEVNULL)
                events = [json.loads(l) for l in (d / ".toas" / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
                call = [e["payload"] for e in events if e.get("kind") == "llm_call"][-1]
                rc = (call.get("response") or {}).get("reasoning_content") or ""
                row = {"effort": effort, "prompt": pid, "wire": prev.get("effort_wire_outcome", ""),
                       "has_rc": bool(call.get("response_has_reasoning_content")), "rc_chars": len(rc),
                       "rc_words": len(rc.split()), "ms": call.get("duration_ms", 0)}
                rows.append(row)
                print(f"r{r} {pid:12s} {effort:6s} | {row['wire']:30s} | has_rc={str(row['has_rc']):5s} | rc_chars={row['rc_chars']:5d} rc_words={row['rc_words']:4d} | ms={row['ms']:6d}", flush=True)
finally:
    shutil.rmtree(root, ignore_errors=True)

print("\n=== SUMMARY ===")
for effort in LEVELS:
    subset = [x for x in rows if x["effort"] == effort]
    chars = [x["rc_chars"] for x in subset]
    words = [x["rc_words"] for x in subset]
    print(f"{effort:6s} (n={len(subset)}, has_rc={sum(x['has_rc'] for x in subset)}/{len(subset)}): "
          f"rc_chars median={statistics.median(chars):.0f} mean={statistics.mean(chars):.0f} min={min(chars)} max={max(chars)} | "
          f"rc_words median={statistics.median(words):.0f} mean={statistics.mean(words):.0f}")
PY
```

Set `EFFORT_LEVELS="unset low high off xhigh"` to include the endpoint's dialect-only values alongside the core comparison.
