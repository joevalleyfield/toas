from __future__ import annotations

HEADS_USAGE = (
    "usage: toas heads [--sources <hot|segments|path> ...]\n"
    "show the selected history graph leaf set as a compact branch-tip view\n"
    "zero-arg scope is hot history\n"
    "use `--sources` to select explicit event-log sources"
)


HISTORY_USAGE = (
    "usage: toas history [limit] [anchor] [--sources <hot|segments|path> ...]\n"
    "show the current root-to-head lineage as a bounded readable window\n"
    "zero-arg scope follows the shared implicit anchor: the current default lineage\n"
    "use `--sources` to select explicit event-log sources"
)


TRANSCRIPT_USAGE = (
    "usage: toas transcript [anchor] [--sources <hot|segments|path> ...]\n"
    "       toas transcript <state-anchor> --attempt attempt<N> [--sources <hot|segments|path> ...]\n"
    "show transcript projection for a selected lineage or recover an original state batch result\n"
    "zero-arg scope is hot history\n"
    "use `--sources` to select explicit event-log sources"
)


LLM_INPUT_USAGE = (
    "usage: toas llm-input [anchor] [--sources <hot|segments|path> ...] [--envelope]\n"
    "show the model-input projection for a selected lineage\n"
    "without a selector, inspect an open fresh channel draft or use hot history\n"
    "use `--sources` to select explicit event-log sources"
)


GRAPH_USAGE = (
    "usage: toas graph [anchor] [-N] [+N] [--projection temporal|consequence] "
    "[--sources <hot|segments|path> ...] [--stitch-diagnostics]\n"
    "show the selected history graph as a topology view across hot history by default\n"
    "use an anchor plus -N/+N to render a bounded local neighborhood\n"
    "use `--sources` to select explicit event-log sources"
)


STEP_USAGE = (
    "usage: toas step [N] [-n <N>|--count <N>|--max-turns <N>] [--preview-request] [--preview-request-pretty] "
    "[--preview-response] [--stdin] [--offline] "
    "[--infer-from <state-label>] [--control <slash_command>] "
    "[--session <transcript_path>] [--surface <surface_id>]\n"
    "Run 'toas step --help' for details and examples."
)


STEP_ASYNC_USAGE = "usage: toas step --async [N] [-n <N>|--count <N>|--max-turns <N>] [--session <transcript_path>] [--surface <surface_id>]"


STEP_HELP = (
    "usage: toas step [N] [options]\n\n"
    "Step session history: synchronize transcript edits into durable history,\n"
    "execute pending tool requests or control directives at the frontier, and\n"
    "run model inference.\n\n"
    "Stepping Budget:\n"
    "  [N]                       Advance up to N turns until quiescence (default: 1).\n"
    "  -n, --count, --max-turns <N>\n"
    "                            Advance up to N turns until quiescence.\n"
    "  --offline                 Run locally. By default, feed recoverable tool and\n"
    "                            command errors back to the model when the step budget allows.\n\n"
    "Input & Ingress:\n"
    "  --session <path>          Path to transcript file (default: session.md).\n"
    "  --stdin                   Read appended transcript content from standard input.\n"
    "  --control <slash_command> Inject and execute a control command turn at the frontier\n"
    '                            (e.g. --control /run or --control "/session show").\n\n'
    "Seeding a Conversation:\n"
    "  For a system prompt, start the transcript with '## TOAS:SYSTEM' and your prompt\n"
    "  text, then add a '## TOAS:USER' turn. Browse 'toas prompts protocol' and render\n"
    "  a prompt body with 'toas prompt <ref>' if you want to use a library asset.\n"
    "  For automatic bootstrap, browse 'toas prompts session-start/templates' and set\n"
    "  'bootstrap_prompt_ref' under [session] in .toas/config.toml. Step an existing\n"
    "  empty transcript to print the seed and a blank user turn. Paste the output\n"
    "  into the transcript and add your request to the blank turn before stepping.\n\n"
    "Inspection & Previews:\n"
    "  --preview-request         Print model-input request messages without invoking the model.\n"
    "                            (Alias: --preview.)\n"
    "  --preview-request-pretty  Print the same model-input request messages with stringified\n"
    "                            JSON payloads unpacked for near-literal human inspection.\n"
    "                            (Implies --preview-request.)\n"
    "  --preview-response        Invoke the model and print raw response content without\n"
    "                            writing results to transcript or durable history.\n\n"
    "Trajectory Steering:\n"
    "  --infer-from <label>      Branch inference from a historical state milestone\n"
    "                            (e.g. --infer-from STATE/1). Requires a typed state transcript.\n\n"
    "Deprecated:\n"
    "  --async                   Spawns daemon RPC background task. Deprecated; prefer\n"
    "                            'toas host serve' stdio protocol instead.\n"
    "  --surface <surface_id>    Target session by bound surface ID. Deprecated; prefer\n"
    "                            direct '--session <path>' targeting.\n\n"
    "Notes:\n"
    "  - Stepping adheres to strict phase ordering: frontier user/control intent is\n"
    "    resolved first, tool calls execute second, and model inference occurs third.\n"
    "  - In a typed state transcript, edit 'state' and optionally add a 'user_tool_calls'\n"
    "    array. Stepping consolidates state edits and executes user tool calls before\n"
    "    prompting the model with resulting state and observations.\n\n"
    "Examples:\n"
    "  toas step                                 # Synchronize and step current session.md\n"
    "  toas step --session .toas/session-task.md # Step explicit session file\n"
    "  cat turn.md | toas step --stdin           # Append turn from stdin and step\n"
    "  toas step --preview-request               # Inspect projected prompt without calling model\n"
    "  toas step --infer-from STATE/2            # Step from explicit prior state milestone"
)


SESSION_CONTINUE_USAGE = (
    "usage: toas session continue [--handoff <message_id>] [--predecessor <transcript_path>] "
    "[--name <session_name>] [--ignore-preceding-graph] [--exclude-tail]"
)


SURFACE_USAGE = "usage: toas surface [list|bind|select|rebind] ..."


WATCH_USAGE = "usage: toas watch <run_id> [--offset <n>] [--follow]"


CANCEL_USAGE = "usage: toas cancel <run_id>"


BACKEND_USAGE = "usage: toas backend [start|stop|restart|status]"


PROMPT_USAGE = "usage: toas prompt <ref> [--mode <direct|mimic>] [--constraint <name> ...]"


PROMPTS_USAGE = "usage: toas prompts [prefix]"


SESSION_PATH_USAGE = "usage: toas session-path"


ANCESTRY_USAGE = "usage: toas ancestry <message_id> [--depth <n>] [--full]"


DIFF_USAGE = "usage: toas diff <head_a> <head_b> [--full]"


INDEX_USAGE = "usage: toas index [rebuild]"


STITCH_USAGE = (
    "usage: toas stitch [events_path] [--output <path> | --in-place] [--no-backup]\n\n"
    "collapse duplicate sibling messages, reparent distinct descendants, and remap non-message references\n"
    "dry-run by default; --in-place writes a timestamped backup and rebuilds events.idx when present"
)


SCRUB_USAGE = (
    "usage: toas scrub [events_path] [--needle-file <path>] [--needle-env <VAR>]\n"
    "                  [--needle-stdin] [--focus-head <head_id>] [--export-restep <path>]\n"
    "                  [--drop-malformed] [--apply | --output <path>] [--force] [--no-backup]\n\n"
    "scan and prune tainted subtrees and audit records without echoing needles or tainted text\n"
    "dry-run by default; reads needles from --needle-file, --needle-env, stdin, or hidden prompt"
)


DAEMON_USAGE = "usage: toas daemon [start|stop|status]"


HOST_USAGE = "usage: toas host serve [--owner-pid <pid>]"


REPLAY_SCRIPT_USAGE = "usage: toas replay-script <script_path> [--output <path>] [--dry-run]"


DEBUG_USAGE = "usage: toas debug cancel-latency <jsonl_path>"


POLICY_USAGE = (
    "usage: toas policy init [--output <path>] [--force] [--dry-run]\n"
    "       toas policy harvest [events_path]\n"
    "       toas policy scaffold [events_path] [--output <path>] [--force] [--dry-run]\n\n"
    "preseed, harvest, and scaffold executable grant policies"
)

SPILL_TELEMETRY_USAGE = (
    "usage: toas spill telemetry [events_path] [--json]\n\n"
    "show aggregate-only spill counts, size distributions, and inferred reread references"
)


SKILL_USAGE = (
    "usage: toas skill <name> | toas skill specialize <name>\n\n"
    "display instructions and metadata for a discovered skill, or specialize a skill for the workspace"
)
SKILLS_USAGE = "usage: toas skills [filter]\n\nlist discovered agent skills across workspace, global, and bundled paths"


NEW_USAGE = (
    "usage: toas new [slug] [--edit] [--lf]\n"
    "       toas new\n\n"
    "create a fresh dated session file (.toas/session-<yyMMdd-HHmm>[-slug].md)\n"
    "slug is optional; --edit opens the created file in your editor\n"
    "creation does not change the default session; pass --session <printed path> to step or offline run\n"
    "--lf writes LF line endings, even on Windows; an untitled file starts with one LF"
)
EDIT_USAGE = (
    "usage: toas edit [path]\n\n"
    "open a session in your editor\n"
    "no path opens the most recent .toas/session-*.md (falls back to .toas/session.md)"
)
OFFLINE_USAGE = (
    "usage: toas offline run [--max-turns <N>] [--session <path>] [--sink <path>]\n"
    "                        [--notify-cmd <cmd>] [--notify-timeout <sec>]\n"
    "                        [--expire-after <sec>] [--quiet]\n"
    "       toas offline resume [block_id] --reply <text> [--force] [--max-turns <N>]\n"
    "                           [--session <path>] [--sink <path>]\n"
    "                           [--notify-cmd <cmd>] [--notify-timeout <sec>]\n"
    "                           [--expire-after <sec>] [--quiet]\n"
    "       toas offline status\n\n"
    "run unattended bounded steps with Layer-3 block notifications, expiry, and replay resume\n"
    "use --force on resume when a pending block has expired or its paused transcript was edited"
)

OUTLINE_USAGE = (
    "usage: toas outline [path] [--stdin] [--depth <N|all>] [--json] [--turns]\n"
    "render a folded intention-tail outline with phonetic turn-handle spans and line numbers\n"
    "falls back to flat turn summaries when a transcript has no intention tails"
)
FLIP_VIEW_USAGE = (
    "usage: toas flip-view [run|bounded|json|python|mixed|yaml|diff|original|next] "
    "[--session <path> | --stdin] [--events <path>] [--line <N>] [--json]\n"
    "flip the plan on line N, or use the frontier or latest assistant when no line is given\n"
    "cycle /run views with the same authority; choose run or bounded explicitly to change it\n"
    "after a shell denial, cycle run, grant-session, grant-workspace, edit or choose bounded\n"
    "edit exposes the first selected operation and preserves --bounded on remaining references"
)
LSP_USAGE = (
    "usage: toas lsp [--debounce-ms <N>] [--coalesce-ms <N>]\n"
    "serve a stdio Language Server Protocol adapter over `toas host` for Helix and other LSP editors\n"
    "supports workspace commands `toas.step` and `toas.cancel`, `$/progress`, and `documentSymbol`"
)
BOARD_USAGE = (
    "usage: toas board [--json] [--workdir <path>] [--local]\n"
    "show the read-only control-plane board for a workspace\n"
    "queries `toas daemon` RPC when attached unless `--local` or `TOAS_RPC_MODE=off` is set,\n"
    "and projects cross-process runs from hot `events.jsonl` with host PID liveness checks"
)

_SUBCOMMAND_HELP: dict[str, str] = {
    "step": STEP_HELP,
    "heads": HEADS_USAGE,
    "history": HISTORY_USAGE,
    "graph": GRAPH_USAGE,
    "transcript": TRANSCRIPT_USAGE,
    "llm-input": LLM_INPUT_USAGE,
    "session": SESSION_CONTINUE_USAGE,
    "surface": SURFACE_USAGE,
    "watch": WATCH_USAGE,
    "cancel": CANCEL_USAGE,
    "backend": BACKEND_USAGE,
    "prompt": PROMPT_USAGE,
    "prompts": PROMPTS_USAGE,
    "skill": SKILL_USAGE,
    "skills": SKILLS_USAGE,
    "session-path": SESSION_PATH_USAGE,
    "ancestry": ANCESTRY_USAGE,
    "diff": DIFF_USAGE,
    "index": INDEX_USAGE,
    "stitch": STITCH_USAGE,
    "scrub": SCRUB_USAGE,
    "daemon": DAEMON_USAGE,
    "service": DAEMON_USAGE,
    "host": HOST_USAGE,
    "transport": HOST_USAGE,
    "replay-script": REPLAY_SCRIPT_USAGE,
    "debug": DEBUG_USAGE,
    "policy": POLICY_USAGE,
    "spill": SPILL_TELEMETRY_USAGE,
    "new": NEW_USAGE,
    "edit": EDIT_USAGE,
    "offline": OFFLINE_USAGE,
    "outline": OUTLINE_USAGE,
    "flip-view": FLIP_VIEW_USAGE,
    "lsp": LSP_USAGE,
    "board": BOARD_USAGE,
    "recover": (
        "usage: toas recover [<run_id>] [--session <path>] [--diff | --json] [--stdin]\n"
        "Print the completed transcript for a background run or the latest run on a surface. "
        "Use --diff for a unified diff or --json to compare with a transcript supplied by "
        "--session or --stdin."
    ),
}


def get_subcommand_help(command: str) -> str | None:
    return _SUBCOMMAND_HELP.get(command)
