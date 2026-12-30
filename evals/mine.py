"""Mine failure and recovery branch prefixes from durable TOAS journals."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

try:
    from grade import advertised_lane, advertised_tools
    from run import check_expect, check_frontier, load_case
except ImportError:  # pragma: no cover - package import fallback
    from .grade import advertised_lane, advertised_tools
    from .run import check_expect, check_frontier, load_case

from toas import step, tools
from toas.config import default_operator_config
from toas.graph import project_transcript, read_logical_history
from toas.graph_control_state_edges import _session_policy_start_index
from toas.graph_message_edges import message_channel
from toas.runtime.fence_activation import classify_fence_activation
from toas.runtime.frontier_intents import (
    analyze_frontier_intents,
    frontier_callable_near_miss_error,
)
from toas.runtime.markdown_fence import scan_markdown_fences
from toas.runtime.native_tool_ingress import normalize_native_tool_calls
from toas.transcript import parse_transcript_document

_SIGNAL_WEIGHTS: dict[str, int] = {
    "ingress_fault": 40,
    "abandoned_branch": 35,
    "tool_error_retry": 30,
    "llm_empty": 25,
    "cancelled": 20,
    "llm_error": 18,
    "turn_limit": 15,
}
_DIVERSITY_BONUS = 15
_SEGMENT_RE = re.compile(r"(\d+)-events\.jsonl(?:\.gz)?")
_POLICY_SCOPED_KINDS = frozenset(
    {
        "policy_override",
        "config_override",
        "config_load_resolution",
        "shell_scope_grant",
        "target_selection",
        "command_context",
        "workspace_scope",
        "claim_delta",
    }
)
_SESSION_RESET_KINDS = frozenset(
    {"policy_override", "config_override", "shell_scope_grant", "target_selection"}
)
_CHANNEL_ROLE_ERR = "channel turn in prefix lineage"


@dataclass(frozen=True)
class Signal:
    kind: str
    summary: str
    detail: str = ""
    event_index: int = -1
    related_id: str | None = None

    @property
    def weight(self) -> int:
        return _SIGNAL_WEIGHTS[self.kind]


@dataclass(frozen=True)
class Candidate:
    cut_id: str
    cut_index: int
    score: int
    signals: tuple[Signal, ...]
    tier1_ok: bool
    tier1_reason: str
    lineage_len: int
    roles: dict[str, int]
    has_branch_policy: bool
    has_claims: bool
    inferred_expect: dict[str, Any]
    expect_note: str
    frontier_preview: str


def resolve_journal_path(target: Path | None) -> Path:
    """Resolve a workspace directory, .toas directory, or events.jsonl path."""
    if target is None:
        cwd = Path.cwd()
        default = cwd / ".toas" / "events.jsonl"
        if default.exists() or (default.parent / "segments").exists():
            return default
        alt = cwd / "events.jsonl"
        if alt.exists() or (alt.parent / "segments").exists():
            return alt
        raise FileNotFoundError(f"no journal found at {default} or {alt}")
    if target.is_dir():
        nested = target / ".toas" / "events.jsonl"
        if nested.exists() or (nested.parent / "segments").exists():
            return nested
        direct = target / "events.jsonl"
        if direct.exists() or (direct.parent / "segments").exists():
            return direct
        raise FileNotFoundError(f"no events.jsonl found under {target}")
    if not target.exists() and not (target.parent / "segments").exists():
        raise FileNotFoundError(f"journal not found: {target}")
    return target


def count_segments(events_path: Path) -> int:
    segments_dir = events_path.parent / "segments"
    if not segments_dir.is_dir():
        return 0
    return sum(1 for entry in segments_dir.iterdir() if _SEGMENT_RE.fullmatch(entry.name))


def _extract_historical_actions(content: str) -> list[dict]:
    """Extract and validate callable actions without rejecting workspace-bound fences."""
    activations = [classify_fence_activation(fence) for fence in scan_markdown_fences(content)]
    turn = {"role": "assistant", "content": content}
    config = default_operator_config()
    analysis = analyze_frontier_intents(step_mod=step, frontier=turn, working=[turn], config=config)
    if (
        analysis.intents.loose_command
        or frontier_callable_near_miss_error(step_mod=step, frontier=turn, config=config)
        or any(candidate["kind"] != "plan" for candidate in analysis.assistant_candidates)
    ):
        raise ValueError("unsupported action")
    plan = [call for candidate in analysis.assistant_candidates for call in candidate["value"]]
    for call in plan:
        tools.validate_call(call)
    if not plan and any(a.status != "inert" for a in activations):
        raise ValueError("unparsed executable fence")
    return plan


def check_ingress_fault(call_payload: dict | None, projected_content: str) -> str | None:
    """Return a concise ingress/parse fault description for a generation, or None."""
    if call_payload is None:
        try:
            _extract_historical_actions(projected_content)
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            return f"invalid callable ({exc})"
        return None

    response = call_payload.get("response")
    if not isinstance(response, dict):
        return None
    body = response.get("content", "")
    if not isinstance(body, str):
        body = ""
    native = response.get("tool_calls") or []
    adv = call_payload.get("native_tool_advertisement") or {}
    lane = advertised_lane(adv) if isinstance(adv, dict) and adv else "unknown"
    try:
        raw = _extract_historical_actions(body)
        staged = _extract_historical_actions(projected_content)
        if native and raw:
            return "mixed native and text actions"
        if native:
            if normalize_native_tool_calls(native) != staged:
                return "native call not staged faithfully"
        elif raw and raw != staged:
            return "text action not staged faithfully"
    except (KeyError, TypeError, ValueError, RuntimeError) as exc:
        return f"invalid callable ({exc})"

    if native and isinstance(adv, dict) and adv.get("request_fields"):
        available = advertised_tools(adv)
        if any(item.get("function", {}).get("name") not in available for item in native):
            return "unadvertised native tool"
    if staged and lane != "unknown" and (lane == "none" or (lane == "native") != bool(native)):
        return "wrong action lane"
    return None


def _is_failed_tool_result(record: dict) -> bool:
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return False
    if payload.get("ok") is False or "error" in payload or "grant_denial" in payload:
        return True
    for key in ("summary", "content"):
        val = payload.get(key)
        if isinstance(val, str) and val.lstrip().startswith("[ERROR]"):
            return True
    return False


def _is_result_user_turn(msg: dict) -> bool:
    return msg.get("role") == "user" and str(msg.get("content", "")).lstrip().startswith(
        "### RESULT"
    )


def _lineage_from_map(by_id: dict[str, dict], head_id: str) -> list[dict]:
    chain: list[dict] = []
    seen: set[str] = set()
    cursor: str | None = head_id
    while isinstance(cursor, str) and cursor in by_id and cursor not in seen:
        seen.add(cursor)
        node = by_id[cursor]
        chain.append(node)
        parent = node.get("parent")
        cursor = parent if isinstance(parent, str) else None
    chain.reverse()
    return chain


def slice_prefix(events: list[dict], cut_id: str) -> tuple[list[dict], list[dict]]:
    """Slice a self-contained, leak-free prefix journal and lineage ending at cut_id."""
    all_msg_by_id = {
        ev["id"]: ev
        for ev in events
        if "role" in ev and "content" in ev and isinstance(ev.get("id"), str)
    }
    if cut_id not in all_msg_by_id:
        raise ValueError(f"unknown cut-point message id: {cut_id}")
    cut_event_idx = next(
        idx for idx, ev in enumerate(events) if "role" in ev and ev.get("id") == cut_id
    )
    prefix_lineage = _lineage_from_map(all_msg_by_id, cut_id)
    prefix_ids = {msg["id"] for msg in prefix_lineage}
    policy_start_idx = _session_policy_start_index(events[: cut_event_idx + 1], head_id=cut_id)

    prefix_events: list[dict] = []
    kept_command_ids: set[str] = set()
    for idx, ev in enumerate(events[: cut_event_idx + 1]):
        if "role" in ev and "content" in ev:
            if ev.get("id") not in prefix_ids:
                continue
            item = dict(ev)
            prov = item.get("provenance")
            if isinstance(prov, dict):
                corrects = prov.get("corrects")
                restep_of = prov.get("restep_of")
                if isinstance(corrects, str) and corrects not in prefix_ids:
                    item["provenance"] = {"source": "user_authored"}
                elif isinstance(restep_of, str) and restep_of not in prefix_ids:
                    item.pop("provenance", None)
            prefix_events.append(item)
            continue

        kind = ev.get("kind")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else None
        related_to = ev.get("related_to")

        if kind == "llm_call":
            if payload is not None and payload.get("message_id") in prefix_ids:
                prefix_events.append(ev)
        elif kind in {"tool_request", "tool_result"}:
            if isinstance(related_to, str) and related_to in prefix_ids:
                prefix_events.append(ev)
        elif kind == "command_request":
            target_head = payload.get("target_head_id") if payload is not None else None
            if (isinstance(related_to, str) and related_to in prefix_ids) or (
                related_to is None and isinstance(target_head, str) and target_head in prefix_ids
            ):
                prefix_events.append(ev)
                if payload is not None and isinstance(payload.get("id"), str):
                    kept_command_ids.add(payload["id"])
        elif kind == "command_result":
            if isinstance(related_to, str) and related_to in kept_command_ids:
                prefix_events.append(ev)
        elif kind in _POLICY_SCOPED_KINDS:
            if idx < policy_start_idx and kind in _SESSION_RESET_KINDS:
                continue
            anchor = (
                related_to
                if isinstance(related_to, str)
                else (
                    ev.get("source_message_id")
                    if isinstance(ev.get("source_message_id"), str)
                    else None
                )
            )
            if anchor is None or anchor in prefix_ids:
                prefix_events.append(ev)
        elif kind in {"compaction_projection", "concept_graph_projection"}:
            if payload is not None and payload.get("projection_message_id") in prefix_ids:
                prefix_events.append(ev)
        elif kind == "lens_artifact":
            prefix_events.append(ev)

    return prefix_events, prefix_lineage


def _infer_single_tool_expect(
    assistant_msg: dict,
    *,
    llm_calls: list[dict],
    tool_results: list[dict],
) -> dict[str, Any] | None:
    if any(_is_failed_tool_result(rec) for rec in tool_results):
        return None
    for call_rec in llm_calls:
        if check_ingress_fault(call_rec.get("payload"), assistant_msg["content"]) is not None:
            return None
    try:
        plan = _extract_historical_actions(assistant_msg["content"])
    except (KeyError, TypeError, ValueError, RuntimeError):
        return None
    if len(plan) != 1:
        return None
    tool_name = plan[0].get("tool_name")
    if not isinstance(tool_name, str) or not tool_name:
        return None
    expect = {"tool": tool_name}
    try:
        check_expect(expect)
    except (ValueError, KeyError, TypeError, RuntimeError):
        return None
    return expect


def _score_signals(signals: list[Signal]) -> int:
    if not signals:
        return 0
    counts: dict[str, int] = defaultdict(int)
    for sig in signals:
        counts[sig.kind] += 1
    base = sum(_SIGNAL_WEIGHTS[kind] for kind in counts)
    diversity = _DIVERSITY_BONUS * (len(counts) - 1)
    multiplicity = sum(min(count - 1, 3) * 5 for count in counts.values())
    return base + diversity + multiplicity


def _match_unlinked_call_cut_point(
    call_idx: int,
    payload: dict,
    user_messages: list[tuple[int, dict]],
) -> str | None:
    req_messages = payload.get("messages")
    if isinstance(req_messages, list) and req_messages:
        last_user_text = next(
            (
                str(item.get("content", ""))
                for item in reversed(req_messages)
                if isinstance(item, dict) and item.get("role") == "user"
            ),
            "",
        )
        if last_user_text:
            for msg_idx, msg in reversed(user_messages):
                if msg_idx > call_idx:
                    continue
                content = str(msg.get("content", "")).strip()
                if content and (content == last_user_text.strip() or content in last_user_text):
                    return msg["id"]
    for msg_idx, msg in reversed(user_messages):
        if msg_idx <= call_idx:
            return msg["id"]
    return None


def _build_graph_index(events: list[dict]) -> dict[str, Any]:
    main_messages: list[tuple[int, dict]] = []
    msg_by_id: dict[str, dict] = {}
    msg_idx_by_id: dict[str, int] = {}
    all_msg_by_id: dict[str, dict] = {}
    children_by_parent: dict[str | None, list[dict]] = defaultdict(list)
    llm_calls_by_msg: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    tool_results_by_msg: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    unlinked_llm_calls: list[tuple[int, dict]] = []
    run_events: list[tuple[int, dict]] = []
    cancel_requests: list[tuple[int, dict]] = []

    for idx, ev in enumerate(events):
        if "role" in ev and "content" in ev and isinstance(ev.get("id"), str):
            all_msg_by_id[ev["id"]] = ev
            if message_channel(ev) is None:
                main_messages.append((idx, ev))
                msg_by_id[ev["id"]] = ev
                msg_idx_by_id[ev["id"]] = idx
                children_by_parent[ev.get("parent")].append(ev)
            continue
        kind = ev.get("kind")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if kind == "llm_call":
            msg_id = payload.get("message_id")
            if isinstance(msg_id, str) and msg_id:
                llm_calls_by_msg[msg_id].append((idx, ev))
            else:
                unlinked_llm_calls.append((idx, ev))
        elif kind == "tool_result":
            rel = ev.get("related_to")
            if isinstance(rel, str) and rel:
                tool_results_by_msg[rel].append((idx, ev))
        elif kind == "run":
            run_events.append((idx, ev))
        elif kind == "cancel_requested":
            cancel_requests.append((idx, ev))

    depth_memo: dict[str, tuple[int, int]] = {}

    def _subtree_rank(node_id: str) -> tuple[int, int]:
        if node_id in depth_memo:
            return depth_memo[node_id]
        children = children_by_parent.get(node_id, [])
        if not children:
            res = (msg_idx_by_id.get(node_id, -1), 1)
        else:
            best = max(_subtree_rank(child["id"]) for child in children)
            res = (best[0], 1 + best[1])
        depth_memo[node_id] = res
        return res

    return {
        "main_messages": main_messages,
        "user_messages": [(idx, m) for idx, m in main_messages if m.get("role") == "user"],
        "msg_by_id": msg_by_id,
        "msg_idx_by_id": msg_idx_by_id,
        "all_msg_by_id": all_msg_by_id,
        "children_by_parent": children_by_parent,
        "llm_calls_by_msg": llm_calls_by_msg,
        "tool_results_by_msg": tool_results_by_msg,
        "unlinked_llm_calls": unlinked_llm_calls,
        "run_events": run_events,
        "cancel_requests": cancel_requests,
        "subtree_rank": _subtree_rank,
    }


def scan_candidates(events: list[dict]) -> list[Candidate]:
    """Scan logical TOAS history and return ranked candidate failure/recovery cut points."""
    graph = _build_graph_index(events)
    msg_by_id: dict[str, dict] = graph["msg_by_id"]
    msg_idx_by_id: dict[str, int] = graph["msg_idx_by_id"]
    children_by_parent: dict[str | None, list[dict]] = graph["children_by_parent"]
    llm_calls_by_msg: dict[str, list[tuple[int, dict]]] = graph["llm_calls_by_msg"]
    tool_results_by_msg: dict[str, list[tuple[int, dict]]] = graph["tool_results_by_msg"]
    user_messages: list[tuple[int, dict]] = graph["user_messages"]
    subtree_rank = graph["subtree_rank"]

    signals_by_cut: dict[str, list[Signal]] = defaultdict(list)
    seen_signal_keys: dict[str, set[tuple[str, str | None, int]]] = defaultdict(set)

    def add_signal(cut_id: str, sig: Signal) -> None:
        if cut_id not in msg_by_id or msg_by_id[cut_id].get("role") != "user":
            return
        dedupe_key = (sig.kind, sig.related_id, sig.event_index)
        if dedupe_key in seen_signal_keys[cut_id]:
            return
        seen_signal_keys[cut_id].add(dedupe_key)
        signals_by_cut[cut_id].append(sig)

    # 1. Assistant generation outcomes (ingress faults, empty, linked errors/cancellations)
    for idx, msg in graph["main_messages"]:
        if msg.get("role") != "assistant":
            continue
        parent = msg_by_id.get(msg.get("parent"))
        if parent is None or parent.get("role") != "user":
            continue
        cut_id = parent["id"]
        linked_calls = llm_calls_by_msg.get(msg["id"], [])
        if linked_calls:
            for call_idx, call_rec in linked_calls:
                payload = call_rec.get("payload") or {}
                if err := payload.get("error"):
                    is_cancel = (
                        payload.get("error_class") == "cancelled" or "cancelled" in str(err).lower()
                    )
                    add_signal(
                        cut_id,
                        Signal(
                            "cancelled" if is_cancel else "llm_error",
                            "cancelled generation" if is_cancel else "errored llm_call",
                            detail=str(err).splitlines()[0][:120],
                            event_index=call_idx,
                            related_id=msg["id"],
                        ),
                    )
                    continue
                if fault := check_ingress_fault(payload, msg["content"]):
                    add_signal(
                        cut_id,
                        Signal(
                            "ingress_fault",
                            f"ingress fault: {fault}",
                            event_index=call_idx,
                            related_id=msg["id"],
                        ),
                    )
                    continue
                resp = payload.get("response")
                if (
                    isinstance(resp, dict)
                    and not str(resp.get("content", "")).strip()
                    and not resp.get("tool_calls")
                ):
                    add_signal(
                        cut_id,
                        Signal(
                            "llm_empty",
                            "empty model response",
                            event_index=call_idx,
                            related_id=msg["id"],
                        ),
                    )
        elif (msg.get("provenance") or {}).get("source") == "llm_generated":
            if not msg["content"].strip():
                add_signal(
                    cut_id,
                    Signal(
                        "llm_empty", "empty assistant turn", event_index=idx, related_id=msg["id"]
                    ),
                )
            elif fault := check_ingress_fault(None, msg["content"]):
                add_signal(
                    cut_id,
                    Signal(
                        "ingress_fault",
                        f"ingress fault: {fault}",
                        event_index=idx,
                        related_id=msg["id"],
                    ),
                )

    # 2. Abandoned assistant branches, sibling corrections, and user rewrites
    for idx, msg in user_messages:
        children = children_by_parent.get(msg["id"], [])
        if len(children) >= 2:
            assistant_children = [c for c in children if c.get("role") == "assistant"]
            has_correction = any(
                (c.get("provenance") or {}).get("source") == "user_correction" for c in children
            )
            if assistant_children and (
                len(assistant_children) >= 2 or has_correction or len(children) >= 2
            ):
                kind_note = (
                    "assistant branch + user correction"
                    if has_correction
                    else f"{len(children)} sibling branches from user frontier"
                )
                add_signal(
                    msg["id"],
                    Signal(
                        "abandoned_branch",
                        kind_note,
                        detail=", ".join(c["id"][:12] for c in children),
                        event_index=idx,
                        related_id=assistant_children[0]["id"],
                    ),
                )
        parent_id = msg.get("parent")
        siblings = children_by_parent.get(parent_id, [])
        if len(siblings) >= 2:
            winner = max(siblings, key=lambda s: subtree_rank(s["id"]))
            if winner["id"] != msg["id"] and any(
                c.get("role") == "assistant" for c in children_by_parent.get(msg["id"], [])
            ):
                add_signal(
                    msg["id"],
                    Signal(
                        "abandoned_branch",
                        "abandoned user branch (rewritten at parent)",
                        detail=f"replaced by {winner['id'][:12]}",
                        event_index=idx,
                        related_id=winner["id"],
                    ),
                )

    # 3. Tool-error retry loops
    for idx, msg in graph["main_messages"]:
        if msg.get("role") != "assistant":
            continue
        results = tool_results_by_msg.get(msg["id"], [])
        failed = [rec for _, rec in results if _is_failed_tool_result(rec)]
        if not failed:
            continue
        children = children_by_parent.get(msg["id"], [])
        result_turns = [c for c in children if _is_result_user_turn(c)]
        user_children = [
            c for c in children if c.get("role") == "user" and not _is_result_user_turn(c)
        ]

        targets: list[tuple[str, str]] = []
        for res_turn in result_turns:
            res_children = children_by_parent.get(res_turn["id"], [])
            follow_users = [c for c in res_children if c.get("role") == "user"]
            if follow_users:
                for follow in follow_users:
                    retried = any(
                        c.get("role") == "assistant"
                        for c in children_by_parent.get(follow["id"], [])
                    )
                    targets.append(
                        (
                            follow["id"],
                            "tool error -> retry" if retried else "tool error -> follow-up",
                        )
                    )
            else:
                retried = any(c.get("role") == "assistant" for c in res_children)
                targets.append(
                    (
                        res_turn["id"],
                        "tool error -> auto-retry" if retried else "tool error result frontier",
                    )
                )
        if not targets and user_children:
            targets.extend((u["id"], "tool error -> user follow-up") for u in user_children)
        if not targets:
            parent = msg_by_id.get(msg.get("parent"))
            if parent is not None and parent.get("role") == "user":
                targets.append((parent["id"], "tool error on assistant turn"))

        tool_name = str((failed[0].get("payload") or {}).get("tool_name") or "tool")
        for target_id, desc in targets:
            add_signal(
                target_id,
                Signal(
                    "tool_error_retry",
                    f"{desc} ({tool_name})",
                    event_index=idx,
                    related_id=msg["id"],
                ),
            )

    # 4. Unlinked errored / cancelled llm_calls
    for call_idx, call_rec in graph["unlinked_llm_calls"]:
        payload = call_rec.get("payload") or {}
        err = payload.get("error")
        if not err:
            continue
        cut_id = _match_unlinked_call_cut_point(call_idx, payload, user_messages)
        if cut_id is None:
            continue
        is_cancel = payload.get("error_class") == "cancelled" or "cancelled" in str(err).lower()
        add_signal(
            cut_id,
            Signal(
                "cancelled" if is_cancel else "llm_error",
                "cancelled generation" if is_cancel else "errored llm_call",
                detail=str(err).splitlines()[0][:120],
                event_index=call_idx,
                related_id=f"llm_call:{call_idx}",
            ),
        )

    # 5. Mid-run cancellations and turn_limit hits from run records
    run_spans: dict[str, dict[str, Any]] = {}
    for idx, rec in graph["run_events"]:
        payload = rec.get("payload") or {}
        run_id = payload.get("run_id")
        status = payload.get("status")
        if not isinstance(run_id, str) or not isinstance(status, str):
            continue
        entry = run_spans.setdefault(
            run_id, {"start": idx, "end": idx, "status": status, "payload": payload}
        )
        entry["end"] = idx
        entry["status"] = status
        entry["payload"] = payload

    for run_id, info in run_spans.items():
        status = info["status"]
        if status not in {"cancelled", "interrupted", "turn_limit"}:
            continue
        end_idx = info["end"]
        cut_id = next(
            (msg["id"] for msg_idx, msg in reversed(user_messages) if msg_idx <= end_idx),
            None,
        )
        if cut_id is None:
            continue
        if status == "turn_limit":
            limit = info["payload"].get("turn_limit")
            detail = f"turn_limit ({limit} turn(s))" if isinstance(limit, int) else "turn_limit"
            add_signal(
                cut_id,
                Signal(
                    "turn_limit",
                    f"run hit {detail}",
                    detail=run_id,
                    event_index=end_idx,
                    related_id=run_id,
                ),
            )
        else:
            add_signal(
                cut_id,
                Signal(
                    "cancelled",
                    f"mid-run {status}",
                    detail=run_id,
                    event_index=end_idx,
                    related_id=run_id,
                ),
            )

    for idx, rec in graph["cancel_requests"]:
        payload = rec.get("payload") or {}
        run_id = payload.get("run_id")
        if (
            isinstance(run_id, str)
            and run_id in run_spans
            and run_spans[run_id]["status"] in {"cancelled", "interrupted"}
        ):
            continue
        cut_id = next(
            (msg["id"] for msg_idx, msg in reversed(user_messages) if msg_idx <= idx), None
        )
        if cut_id is not None:
            add_signal(
                cut_id,
                Signal(
                    "cancelled", "cancel_requested", event_index=idx, related_id=str(run_id or idx)
                ),
            )

    # 6. Build scored Candidate records with Tier-1 validation and leak-free expectation inference
    candidates: list[Candidate] = []
    for cut_id, sigs in signals_by_cut.items():
        prefix_events, prefix_lineage = slice_prefix(events, cut_id)
        if any(message_channel(m) is not None for m in prefix_lineage):
            tier1_ok, tier1_reason = False, _CHANNEL_ROLE_ERR
        else:
            session_md = project_transcript(prefix_events, head_id=cut_id)
            try:
                check_frontier(session_md)
                tier1_ok, tier1_reason = True, "ok"
            except ValueError as exc:
                tier1_ok, tier1_reason = False, str(exc)

        roles: dict[str, int] = defaultdict(int)
        for m in prefix_lineage:
            roles[str(m.get("role", "unknown"))] += 1
        has_policy = any(
            ev.get("kind") in _POLICY_SCOPED_KINDS - {"claim_delta"} for ev in prefix_events
        )
        has_claims = any(ev.get("kind") == "claim_delta" for ev in prefix_events)

        inferred_expect, expect_note = _infer_candidate_expect(
            cut_id=cut_id,
            children=children_by_parent.get(cut_id, []),
            subtree_rank=subtree_rank,
            llm_calls_by_msg=llm_calls_by_msg,
            tool_results_by_msg=tool_results_by_msg,
        )
        preview = " ".join(str(msg_by_id[cut_id].get("content", "")).split())
        if len(preview) > 100:
            preview = preview[:97] + "..."

        candidates.append(
            Candidate(
                cut_id=cut_id,
                cut_index=msg_idx_by_id[cut_id],
                score=_score_signals(sigs),
                signals=tuple(sorted(sigs, key=lambda s: (-s.weight, s.kind, s.event_index))),
                tier1_ok=tier1_ok,
                tier1_reason=tier1_reason,
                lineage_len=len(prefix_lineage),
                roles=dict(roles),
                has_branch_policy=has_policy,
                has_claims=has_claims,
                inferred_expect=inferred_expect,
                expect_note=expect_note,
                frontier_preview=preview,
            )
        )

    candidates.sort(key=lambda c: (-c.score, not c.tier1_ok, -c.cut_index, c.cut_id))
    return candidates


def _infer_candidate_expect(
    *,
    cut_id: str,
    children: list[dict],
    subtree_rank,
    llm_calls_by_msg: dict[str, list[tuple[int, dict]]],
    tool_results_by_msg: dict[str, list[tuple[int, dict]]],
) -> tuple[dict[str, Any], str]:
    del cut_id
    if len(children) >= 2:
        winner = max(children, key=lambda c: subtree_rank(c["id"]))
        if winner.get("role") == "assistant":
            inferred = _infer_single_tool_expect(
                winner,
                llm_calls=[rec for _, rec in llm_calls_by_msg.get(winner["id"], [])],
                tool_results=[rec for _, rec in tool_results_by_msg.get(winner["id"], [])],
            )
            if inferred is not None:
                return inferred, f"inferred from winning sibling {winner['id'][:12]}"
    elif len(children) == 1 and children[0].get("role") == "assistant":
        only = children[0]
        if tool_results_by_msg.get(only["id"]):
            inferred = _infer_single_tool_expect(
                only,
                llm_calls=[rec for _, rec in llm_calls_by_msg.get(only["id"], [])],
                tool_results=[rec for _, rec in tool_results_by_msg.get(only["id"], [])],
            )
            if inferred is not None:
                return inferred, f"inferred from succeeding retry {only['id'][:12]}"
    return {"forbid": ["[ERROR]"]}, "baseline non-error placeholder; review before grading"


def select_candidate(candidates: list[Candidate], selector: str | None) -> tuple[int, Candidate]:
    if not candidates:
        raise ValueError("no failure/recovery candidates found")
    if selector is None:
        return 1, candidates[0]
    if selector.isdigit():
        rank = int(selector)
        if not 1 <= rank <= len(candidates):
            raise ValueError(f"candidate rank {rank} out of range (1..{len(candidates)})")
        return rank, candidates[rank - 1]
    clean = selector.replace("*", "")
    matches = [
        (idx, cand)
        for idx, cand in enumerate(candidates, 1)
        if cand.cut_id == clean
        or cand.cut_id.startswith(clean)
        or cand.cut_id.startswith(f"m_{clean}")
    ]
    if not matches:
        raise ValueError(f"no candidate matching {selector!r}")
    if len(matches) > 1:
        raise ValueError(f"ambiguous candidate selector {selector!r}")
    return matches[0]


def resolve_export_expect(
    candidate: Candidate, args: argparse.Namespace
) -> tuple[dict[str, Any], str]:
    explicit: dict[str, Any] = {}
    if getattr(args, "expect_tool", None):
        explicit["tool"] = args.expect_tool
    if getattr(args, "expect_args", None):
        explicit["args"] = json.loads(args.expect_args)
    if getattr(args, "expect_exact", None) is not None:
        explicit["exact"] = args.expect_exact
    if getattr(args, "expect_contains", None):
        explicit["contains"] = list(args.expect_contains)
    if getattr(args, "expect_forbid", None):
        explicit["forbid"] = list(args.expect_forbid)
    if explicit:
        check_expect(explicit)
        return explicit, "operator-supplied expectations"
    check_expect(candidate.inferred_expect)
    return candidate.inferred_expect, candidate.expect_note


def export_candidate(
    events: list[dict],
    candidate: Candidate,
    dest_dir: Path,
    *,
    expect: dict[str, Any],
    expect_note: str,
    overwrite: bool = False,
) -> dict[str, Path]:
    """Export a self-contained Tier-1 case (case.yaml, session.md, events.jsonl) to dest_dir."""
    if not candidate.tier1_ok:
        raise ValueError(
            f"candidate {candidate.cut_id} is not Tier-1 compatible: {candidate.tier1_reason}"
        )
    prefix_events, _ = slice_prefix(events, candidate.cut_id)
    session_md = project_transcript(prefix_events, head_id=candidate.cut_id)
    check_frontier(session_md)
    check_expect(expect)

    targets = {
        "case": dest_dir / "case.yaml",
        "session": dest_dir / "session.md",
        "events": dest_dir / "events.jsonl",
    }
    if not overwrite:
        existing = [path.name for path in targets.values() if path.exists()]
        if existing:
            raise FileExistsError(
                f"destination already contains {', '.join(existing)} (pass --overwrite to replace)"
            )

    dest_dir.mkdir(parents=True, exist_ok=True)
    signal_tags = ", ".join(dict.fromkeys(sig.kind for sig in candidate.signals))
    header = (
        f"# Mined from cut point {candidate.cut_id} (signals: {signal_tags})\n# {expect_note}\n"
    )
    case_body = yaml.safe_dump({"expect": expect}, sort_keys=False, allow_unicode=True)
    targets["case"].write_text(header + case_body, encoding="utf-8", newline="\n")
    targets["session"].write_text(session_md, encoding="utf-8", newline="\n")
    events_text = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in prefix_events)
    targets["events"].write_text(events_text, encoding="utf-8", newline="\n")

    # Verify against evals/run.py's exact case loader.
    load_case(targets["case"], dest_dir.name)
    return targets


def _format_turn_preview(turn: dict, index: int, *, full: bool) -> list[str]:
    role = str(turn.get("role", "user")).upper()
    content = str(turn.get("content", ""))
    lines = [f"  [{index}] TOAS:{role}"]
    if full:
        for line in content.splitlines():
            lines.append(f"      {line}")
    else:
        body_lines = content.splitlines()
        shown = body_lines[:4]
        for line in shown:
            lines.append(f"      {line[:120] + ('...' if len(line) > 120 else '')}")
        if len(body_lines) > 4:
            lines.append(f"      ... ({len(body_lines) - 4} more line(s))")
    return lines


def render_preview_report(
    *,
    events_path: Path,
    segment_count: int,
    total_events: int,
    all_candidates: list[Candidate],
    shown_candidates: list[Candidate],
    selected_rank: int | None,
    selected: Candidate | None,
    prefix_events: list[dict] | None,
    session_md: str | None,
    limit: int,
    full_preview: bool,
) -> str:
    tier1_count = sum(1 for c in all_candidates if c.tier1_ok)
    lines = [
        f"journal: {events_path} (segments={segment_count}, logical_records={total_events})",
        f"candidates: {len(all_candidates)} total ({tier1_count} tier1-ready)",
    ]
    if not shown_candidates:
        lines.append("no matching candidates found.")
        return "\n".join(lines)

    display = shown_candidates if limit <= 0 else shown_candidates[:limit]
    lines.append("")
    lines.append("ranked candidates:")
    for rank, cand in enumerate(display, 1):
        marker = "*" if rank == selected_rank else " "
        tier1 = "tier1" if cand.tier1_ok else f"non-tier1: {cand.tier1_reason}"
        tags = ",".join(dict.fromkeys(sig.kind for sig in cand.signals))
        lines.append(
            f"{marker} #{rank:<2d} score={cand.score:<3d} {cand.cut_id[:16]}  "
            f"[{tier1}]  signals={tags}  turns={cand.lineage_len}"
        )
        lines.append(f"      frontier: {cand.frontier_preview}")
    if limit > 0 and len(shown_candidates) > limit:
        lines.append(f"  ... ({len(shown_candidates) - limit} more; pass --limit 0 to show all)")

    if selected is not None and prefix_events is not None and session_md is not None:
        role_summary = ", ".join(f"{k}={v}" for k, v in sorted(selected.roles.items()))
        lines.extend(
            [
                "",
                f"selected preview: #{selected_rank} {selected.cut_id} (score={selected.score})",
                f"  tier1: {'ready' if selected.tier1_ok else f'no ({selected.tier1_reason})'}",
                f"  lineage: {selected.lineage_len} turn(s) ({role_summary}), "
                f"prefix_records={len(prefix_events)}, "
                f"branch_policy={'yes' if selected.has_branch_policy else 'no'}, "
                f"claims={'yes' if selected.has_claims else 'no'}",
                "  signals:",
            ]
        )
        for sig in selected.signals:
            extra = f" — {sig.detail}" if sig.detail else ""
            lines.append(f"    - [{sig.kind} +{sig.weight}] {sig.summary}{extra}")
        lines.append("  prefix transcript preview:")
        doc = parse_transcript_document(session_md)
        for idx, turn in enumerate(doc.main_turns, 1):
            lines.extend(_format_turn_preview(turn, idx, full=full_preview))
        lines.append("")
        lines.append(
            "preview only (no files written). To export privately: "
            f"--select {selected_rank} --export /path/to/private/case"
        )
    return "\n".join(lines)


def _json_payload(
    *,
    events_path: Path,
    segment_count: int,
    total_events: int,
    shown_candidates: list[Candidate],
    selected_rank: int | None,
    selected: Candidate | None,
    prefix_events: list[dict] | None,
    session_md: str | None,
    exported: dict[str, Path] | None = None,
) -> dict[str, Any]:
    return {
        "journal": str(events_path),
        "segments": segment_count,
        "logical_records": total_events,
        "candidates": [
            {
                "rank": idx,
                "cut_id": cand.cut_id,
                "score": cand.score,
                "tier1_ok": cand.tier1_ok,
                "tier1_reason": cand.tier1_reason,
                "lineage_len": cand.lineage_len,
                "signals": [
                    {"kind": s.kind, "weight": s.weight, "summary": s.summary, "detail": s.detail}
                    for s in cand.signals
                ],
                "frontier_preview": cand.frontier_preview,
            }
            for idx, cand in enumerate(shown_candidates, 1)
        ],
        "selected": (
            {
                "rank": selected_rank,
                "cut_id": selected.cut_id,
                "prefix_record_count": len(prefix_events or ()),
                "session_md": session_md,
                "inferred_expect": selected.inferred_expect,
            }
            if selected is not None
            else None
        ),
        "exported": {k: str(v) for k, v in exported.items()} if exported else None,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "journal",
        nargs="?",
        type=Path,
        default=None,
        help="Path to events.jsonl, .toas directory, or workspace (default: .toas/events.jsonl)",
    )
    parser.add_argument(
        "--select",
        default=None,
        help="Candidate rank (1-based) or cut-point message ID/prefix (default: 1)",
    )
    parser.add_argument(
        "--export",
        type=Path,
        default=None,
        metavar="DIR",
        help="Explicit private destination directory to write case.yaml, session.md, events.jsonl",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting existing files in --export DIR",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum ranked candidates to display (0 for all, default: 20)",
    )
    parser.add_argument(
        "--tier1-only",
        action="store_true",
        help="Filter candidates to Tier-1 compatible prefixes",
    )
    parser.add_argument(
        "--full-preview",
        action="store_true",
        help="Show complete reconstructed turn bodies in preview output",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output",
    )
    parser.add_argument("--expect-tool", help="Override exported expect.tool")
    parser.add_argument("--expect-args", help="JSON object for exported expect.args")
    parser.add_argument("--expect-exact", help="Override exported expect.exact")
    parser.add_argument("--expect-contains", action="append", help="Add exported expect.contains")
    parser.add_argument("--expect-forbid", action="append", help="Add exported expect.forbid")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        events_path = resolve_journal_path(args.journal)
        events = read_logical_history(str(events_path))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    segment_count = count_segments(events_path)
    all_candidates = scan_candidates(events)
    shown_candidates = (
        [cand for cand in all_candidates if cand.tier1_ok] if args.tier1_only else all_candidates
    )

    selected_rank: int | None = None
    selected: Candidate | None = None
    prefix_events: list[dict] | None = None
    session_md: str | None = None
    if shown_candidates:
        try:
            selected_rank, selected = select_candidate(shown_candidates, args.select)
        except ValueError as exc:
            parser.error(str(exc))
        prefix_events, _ = slice_prefix(events, selected.cut_id)
        session_md = project_transcript(prefix_events, head_id=selected.cut_id)
    elif args.select is not None or args.export is not None:
        parser.error("no matching candidates available")

    exported: dict[str, Path] | None = None
    if args.export is not None:
        assert selected is not None
        try:
            expect, expect_note = resolve_export_expect(selected, args)
            exported = export_candidate(
                events,
                selected,
                args.export,
                expect=expect,
                expect_note=expect_note,
                overwrite=args.overwrite,
            )
        except (OSError, ValueError, json.JSONDecodeError, yaml.YAMLError) as exc:
            parser.error(str(exc))

    if args.json:
        print(
            json.dumps(
                _json_payload(
                    events_path=events_path,
                    segment_count=segment_count,
                    total_events=len(events),
                    shown_candidates=shown_candidates,
                    selected_rank=selected_rank,
                    selected=selected,
                    prefix_events=prefix_events,
                    session_md=session_md,
                    exported=exported,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if exported is not None:
        assert selected is not None
        print(
            f"exported candidate #{selected_rank} ({selected.cut_id}) to {args.export}:\n"
            + "\n".join(f"  - {path}" for path in exported.values())
        )
        return 0

    print(
        render_preview_report(
            events_path=events_path,
            segment_count=segment_count,
            total_events=len(events),
            all_candidates=all_candidates,
            shown_candidates=shown_candidates,
            selected_rank=selected_rank,
            selected=selected,
            prefix_events=prefix_events,
            session_md=session_md,
            limit=args.limit,
            full_preview=args.full_preview,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
