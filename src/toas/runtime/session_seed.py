"""Select the authored opening and refresh generated capabilities on rollover."""

import re
from dataclasses import dataclass

from ..config import OperatorConfig
from ..graph_message_edges import POLICY_OVERLAY_START
from ..prompts import PromptRenderOptions, load_prompt_ref, parse_prompt_ref
from ..shell_intent import extract_loose_command
from ..transcript import parse_transcript, transcript_directive_matches
from .frontier_resolution import extract_operator_commands, extract_staged_plan
from .intent_arbitration_edges import select_user_intent_candidates


@dataclass(frozen=True)
class ContinuationSeed:
    messages: list[dict]
    ref: str


_HEADINGS = re.compile(r"### .+|#### Running code \(`<lang> exec`\)")
_TOOL_BLOCK = re.compile(r"(?ms)^### TOAS TOOL DEFINITIONS\n.*?(?=^### Text-callable action lane$)")


def _has_user_intent(content: str) -> bool:
    if (
        POLICY_OVERLAY_START in content
        or extract_loose_command(content)[0]
        or extract_staged_plan(content)
    ):
        return True
    return bool(
        select_user_intent_candidates(
            content=content,
            plan=None,
            operator_command=None,
            shell_command=None,
            shell_argv=None,
            yaml_position="tail",
            operator_commands=extract_operator_commands(content),
        )
    )


def _opening_ref(node: dict) -> str | None:
    content = node["content"]
    role = node["role"]
    if role not in {"system", "user"} or not content:
        return None
    headings = {match[0] for _, match in transcript_directive_matches(content, _HEADINGS)}
    template = "### TOAS ROLE & WORKING STANCE" in headings and bool(
        headings & {"### Text-callable action lane", "### TOAS CONVERSATION & SYNTHESIS"}
    )
    if role == "user":
        if not template and not content.startswith("### TOAS SEED\n"):
            return None
        if _has_user_intent(content):
            return None
    if template:
        return parse_prompt_ref(
            "code-fences" if "#### Running code (`<lang> exec`)" in headings else "default"
        )
    return f"transcript/{role}"


def _refresh_tools(content: str, ref: str, options: PromptRenderOptions) -> str:
    if ref.startswith("transcript/"):
        return content
    rendered = load_prompt_ref(ref, options=options)
    block = _TOOL_BLOCK.search(rendered)
    return _TOOL_BLOCK.sub(lambda _: block[0] if block else "", content, count=1)


def _seed_message(seed: str) -> dict:
    parsed = parse_transcript(seed)
    if parsed:
        if len(parsed) != 1 or parsed[0].get("role") != "user":
            raise RuntimeError("bootstrap seed must compose to one user message")
        return {"role": "user", "content": str(parsed[0]["content"]).strip()}
    return {"role": "user", "content": seed.strip()}


def continuation_seed(
    *,
    nodes: list[dict],
    lineage: list[dict],
    policy: dict,
    config: OperatorConfig,
    options: PromptRenderOptions,
) -> ContinuationSeed:
    source = policy["sources"].get("session.bootstrap_prompt_ref", {}).get("source_id")
    chosen = any(
        node["id"] == source and POLICY_OVERLAY_START not in node["content"] for node in lineage
    )
    messages = []
    ref = ""
    # A USER /prompt after SYSTEM becomes a second opening turn on the next
    # transcript. Keep the pair even after the original command falls away.
    for opening in nodes[:2] if nodes[0]["role"] == "system" else nodes[:1]:
        authored_ref = _opening_ref(opening)
        if not authored_ref or (opening["role"] == "user" and chosen):
            break
        content = _refresh_tools(opening["content"], authored_ref, options)
        messages.append({"role": opening["role"], "content": content})
        ref = authored_ref
    if messages and not chosen:
        return ContinuationSeed(messages, ref)
    ref = parse_prompt_ref(config.session.bootstrap_prompt_ref)
    seed = load_prompt_ref(
        ref,
        mode=config.prompt.mode,
        constraints=list(config.prompt.constraints),
        options=options,
    )
    messages.append(_seed_message(seed))
    return ContinuationSeed(messages, ref)
