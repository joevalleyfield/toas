"""Provider-agnostic continuation ID derivation and per-endpoint wire projection."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from pathlib import Path

from ..config_overrides import deep_merge
from ..graph import message_id_for
from ..llm import Settings

CONTINUATION_ID_STRATEGIES = ("off", "session", "branch")
_LITERAL_PREFIX = "literal:"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,64}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
_BODY_SEGMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RESERVED_HEADERS = frozenset(
    {
        "authorization",
        "content-length",
        "content-type",
        "cookie",
        "host",
        "proxy-authorization",
        "x-api-key",
        "x-goog-api-key",
    }
)


@dataclass(frozen=True)
class ContinuationAffinity:
    strategy: str
    value: str
    carriers: tuple[str, ...]
    headers: dict[str, str]
    body_fields: dict[str, object]
    error: str = ""

    def audit_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "strategy": self.strategy,
            "value": self.value,
            "carriers": list(self.carriers),
        }
        if self.error:
            payload["error"] = self.error
        return payload


def validate_continuation_strategy(
    raw: object, *, scope: str = "llm.wire.continuation.strategy"
) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{scope}: expected off|session|branch|literal:<id>, got {raw!r}")
    text = raw.strip()
    lower = text.lower()
    if lower in CONTINUATION_ID_STRATEGIES:
        return lower
    if lower.startswith(_LITERAL_PREFIX):
        literal = text[len(_LITERAL_PREFIX) :].strip()
        if not _SAFE_ID_RE.match(literal):
            raise ValueError(
                f"{scope}: literal value must be 1-64 safe ASCII characters ([A-Za-z0-9._:/-]+), got {literal!r}"
            )
        return f"{_LITERAL_PREFIX}{literal}"
    raise ValueError(f"{scope}: expected off|session|branch|literal:<id>, got {raw!r}")


def _parse_single_carrier(item: object, *, scope: str) -> str | None:
    if not isinstance(item, str):
        raise ValueError(f"{scope}: carrier must be a string, got {item!r}")
    spec = item.strip()
    if not spec or spec.lower() == "off":
        return None
    kind, sep, target = spec.partition(":")
    kind_norm = kind.strip().lower()
    target_norm = target.strip()
    if not sep or kind_norm not in {"header", "body"} or not target_norm:
        raise ValueError(f"{scope}: expected 'header:<name>' or 'body:<field>', got {item!r}")
    if kind_norm == "header":
        if not _HEADER_NAME_RE.match(target_norm) or target_norm.lower() in _RESERVED_HEADERS:
            raise ValueError(f"{scope}: invalid or reserved header name {target_norm!r}")
        return f"header:{target_norm}"
    if not all(_BODY_SEGMENT_RE.match(seg) for seg in target_norm.split(".")):
        raise ValueError(f"{scope}: invalid body field path {target_norm!r}")
    return f"body:{target_norm}"


def parse_continuation_carriers(
    raw: object, *, scope: str = "llm.wire.continuation.carriers"
) -> tuple[str, ...]:
    if raw is None or raw == "":
        return ()
    if isinstance(raw, str):
        items: list[object] = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ValueError(f"{scope}: expected a string or list of carrier specs, got {raw!r}")
    parsed: list[str] = []
    for item in items:
        normalized = _parse_single_carrier(item, scope=scope)
        if normalized is not None and normalized not in parsed:
            parsed.append(normalized)
    return tuple(parsed)


def merge_continuation_carriers(
    base: dict[str, tuple[str, ...]],
    incoming: object,
) -> dict[str, tuple[str, ...]]:
    merged = dict(base)
    if incoming is None:
        return merged
    if not isinstance(incoming, dict):
        raise ValueError("llm.wire.continuation.carriers: expected a table keyed by endpoint id")
    for endpoint_id, raw_carriers in incoming.items():
        key = str(endpoint_id).strip()
        if not key:
            continue
        carriers = parse_continuation_carriers(
            raw_carriers, scope=f"llm.wire.continuation.carriers.{key}"
        )
        if carriers:
            merged[key] = carriers
        else:
            merged.pop(key, None)
    return merged


def _derive_root_seed(*, working: list[dict], events: list[dict], events_path: Path) -> str:
    for node in working:
        if isinstance(node.get("id"), str) and node["id"].strip():
            return node["id"].strip()
    for event in events:
        if (
            event.get("type") == "message"
            and isinstance(event.get("id"), str)
            and event["id"].strip()
        ):
            return event["id"].strip()
    for node in working:
        if isinstance(node.get("role"), str) and isinstance(node.get("content"), str):
            return message_id_for(parent=None, role=node["role"], content=node["content"])
    return str(events_path.resolve())


def _derive_branch_fork_ids(*, working: list[dict], events: list[dict]) -> tuple[str, ...]:
    children_by_parent: dict[str, set[str]] = {}
    for event in events:
        if event.get("type") != "message":
            continue
        msg_id = event.get("id")
        if not isinstance(msg_id, str) or not msg_id:
            continue
        parent = event.get("parent")
        parent_key = parent if isinstance(parent, str) and parent else ""
        children_by_parent.setdefault(parent_key, set()).add(msg_id)
    forks: list[str] = []
    for node in working:
        msg_id = node.get("id")
        if not isinstance(msg_id, str) or not msg_id:
            continue
        parent = node.get("parent")
        parent_key = parent if isinstance(parent, str) and parent else ""
        if len(children_by_parent.get(parent_key, ())) > 1:
            forks.append(msg_id)
    return tuple(forks)


def derive_continuation_id(
    *,
    strategy: str,
    working: list[dict],
    events: list[dict],
    events_path: Path,
) -> str | None:
    if strategy == "off":
        return None
    if strategy.startswith(_LITERAL_PREFIX):
        return strategy[len(_LITERAL_PREFIX) :]
    root_seed = _derive_root_seed(working=working, events=events, events_path=events_path)
    if strategy == "branch":
        forks = _derive_branch_fork_ids(working=working, events=events)
        raw_key = f"branch:{root_seed}:{'/'.join(forks)}" if forks else f"branch:{root_seed}"
    else:
        raw_key = f"session:{root_seed}"
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
    return f"toas_{digest}"


def resolve_continuation_affinity(
    *,
    strategy: str,
    carriers: tuple[str, ...],
    provider: str,
    working: list[dict],
    events: list[dict],
    events_path: Path,
) -> ContinuationAffinity | None:
    if strategy == "off" or not carriers:
        return None
    value = derive_continuation_id(
        strategy=strategy, working=working, events=events, events_path=events_path
    )
    assert value is not None
    headers: dict[str, str] = {}
    body_fields: dict[str, object] = {}
    for spec in carriers:
        kind, _, target = spec.partition(":")
        if kind == "header":
            headers[target] = value
        else:
            if provider == "gemini-rest":
                return ContinuationAffinity(
                    strategy=strategy,
                    value=value,
                    carriers=carriers,
                    headers={},
                    body_fields={},
                    error=(
                        f"continuation_carriers {spec!r} unsupported for provider 'gemini-rest'. "
                        "Gemini REST rejects unknown JSON body fields; use a header:<name> carrier."
                    ),
                )
            nested: object = value
            for segment in reversed(target.split(".")):
                nested = {segment: nested}
            assert isinstance(nested, dict)
            body_fields = deep_merge(body_fields, nested)
    return ContinuationAffinity(
        strategy=strategy,
        value=value,
        carriers=carriers,
        headers=headers,
        body_fields=body_fields,
    )


def apply_continuation_affinity(
    policy, *, config, route, working: list[dict], events: list[dict], events_path: Path
):
    continuation = config.llm.continuation
    endpoint_id = route.resolved_endpoint_id or ""
    carriers = continuation.carriers.get(endpoint_id) or continuation.carriers.get("default", ())
    affinity = resolve_continuation_affinity(
        strategy=continuation.strategy,
        carriers=carriers,
        provider=route.selected_settings.llm_provider,
        working=working,
        events=events,
        events_path=events_path,
    )
    if affinity is None:
        return policy
    extra_body = (
        deep_merge(dict(policy.extra_body or {}), affinity.body_fields)
        if affinity.body_fields
        else policy.extra_body
    )
    return replace(policy, extra_body=extra_body, continuation=affinity)


def prepare_model_wire_inputs(plan, generation) -> tuple[Settings, dict | None, str]:
    extra_body = getattr(generation, "extra_body", {})
    advertisement = getattr(plan, "native_tool_advertisement", None)
    continuation = getattr(generation, "continuation", None)
    error = str(
        getattr(generation, "effort_error", "")
        or (advertisement or {}).get("error")
        or getattr(continuation, "error", "")
        or ""
    )
    if advertisement and advertisement["request_fields"]:
        extra_body = {**(extra_body or {}), **advertisement["request_fields"]}
    settings = (
        replace(plan.selected_settings, extra_headers=tuple(continuation.headers.items()))
        if continuation and continuation.headers
        else plan.selected_settings
    )
    return settings, extra_body, error
