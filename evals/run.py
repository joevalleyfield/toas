"""Run trusted branch-prefix probes with the installed TOAS CLI."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

import yaml
from grade import Trial, advertised_lane, advertised_tools, grade

from toas import step, tools
from toas.config import (
    apply_overrides,
    default_operator_config,
    discover_config_paths,
    load_file_config_with_diagnostics,
    override_config_path,
)
from toas.graph import read_logical_history
from toas.runtime.fence_activation import classify_fence_activation
from toas.runtime.frontier_intents import analyze_frontier_intents, has_channel_frontier_candidates
from toas.runtime.markdown_fence import scan_markdown_fences
from toas.runtime.model_invocation_contracts import resolve_active_model_settings
from toas.runtime.plan_recovery_projection import pending_retry
from toas.runtime.source_selection import materialized_reference
from toas.runtime.step_context_runtime import extract_frontier_step_directive
from toas.transcript import parse_transcript_document


class CaseLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ValueError("duplicate case key")
        return mapping


@dataclass(frozen=True)
class Case:
    transcript: bytes
    journal: bytes
    expect: dict
    label: str


def check_expect(expect: dict) -> None:
    fields = {"tool", "args", "exact", "contains", "forbid"}
    if not isinstance(expect, dict) or not expect or expect.keys() - fields:
        raise ValueError("invalid expectations")
    for key in ("tool", "exact"):
        if key in expect and (not isinstance(expect[key], str) or not expect[key].strip()):
            raise ValueError("expected nonempty text")
    for key in ("contains", "forbid"):
        if key in expect and (
            not isinstance(expect[key], list)
            or not expect[key]
            or not all(isinstance(item, str) and item.strip() for item in expect[key])
        ):
            raise ValueError("expected a list of nonempty strings")
    if "tool" in expect:
        tools.get_tool(expect["tool"])
    if "args" in expect:
        if "tool" not in expect or not isinstance(expect["args"], dict):
            raise ValueError("args requires a tool and a mapping")
        tools.validate_call({"tool_name": expect["tool"], "args": expect["args"]})


def check_frontier(transcript: str) -> None:
    _, normalized = extract_frontier_step_directive(
        transcript.replace("\r\n", "\n").replace("\r", "\n")
    )
    document = parse_transcript_document(normalized)
    turns = document.main_turns
    if (
        document.channels
        or not turns
        or any(turn["role"] not in {"user", "assistant", "control"} for turn in turns)
        or turns[-1]["role"] != "user"
        or not turns[-1]["content"].strip()
    ):
        raise ValueError("expected an ordinary user generation frontier")
    frontier = turns[-1]
    content = frontier["content"]
    if any(
        classify_fence_activation(fence).status != "inert"
        for fence in scan_markdown_fences(content)
    ):
        raise ValueError("callable frontier refused")
    config = default_operator_config()
    analysis = analyze_frontier_intents(
        step_mod=step, frontier=frontier, working=turns, config=config
    )
    if (
        analysis.has_callable_intent
        or has_channel_frontier_candidates(frontier, analysis, config)
        or analysis.intents.operator_commands
        or materialized_reference(content)
        or pending_retry(content)
    ):
        raise ValueError("callable frontier refused")


def load_case(path: Path, label: str) -> Case:
    data = yaml.load(path.read_bytes(), Loader=CaseLoader)
    if not isinstance(data, dict) or data.keys() - {"transcript", "expect"}:
        raise ValueError("unknown case field")
    check_expect(data.get("expect"))
    session = path.with_name("session.md")
    if "transcript" in data:
        if session.exists() or not isinstance(data["transcript"], str):
            raise ValueError("expected exactly one transcript")
        transcript = data["transcript"].encode()
    else:
        transcript = session.read_bytes()
    check_frontier(transcript.decode())
    journal = path.with_name("events.jsonl")
    return Case(
        transcript, journal.read_bytes() if journal.exists() else b"", data["expect"], label
    )


@dataclass(frozen=True)
class Variant:
    env: dict[str, str]
    endpoint: str
    provider: str
    model: str
    lane: str
    effort: str


def variant(path: Path | None) -> Variant:
    env = dict(os.environ, TOAS_RPC_MODE="off")
    paths = discover_config_paths(workdir=Path.cwd())
    inherited = override_config_path()
    if path:
        paths = (*(paths[:-1] if inherited else paths), path.resolve(strict=True))
    if path or inherited:
        env["TOAS_CONFIG_OVERRIDE"] = str(paths[-1])
    config = default_operator_config()
    for source in paths:
        override, errors = load_file_config_with_diagnostics(source)
        if errors or (source == paths[-1] and (path or inherited) and not override):
            raise ValueError("invalid configuration")
        if override:
            config = apply_overrides(config, override)
    settings = resolve_active_model_settings(
        workspace_root=Path.cwd(), operator_config=config, events=[]
    )
    endpoint = settings.llm_base_url
    urls = {config.llm.base_url, env.get("TOAS_LLM_BASE_URL")}
    urls.update(entry.base_url for entry in config.llm.endpoints)
    if (
        not endpoint
        or endpoint not in urls
        or urlsplit(endpoint).scheme not in {"http", "https"}
        or not urlsplit(endpoint).hostname
    ):
        raise ValueError("explicit model endpoint required")
    lane = config.capability_advertisement.lane
    return Variant(
        env,
        endpoint,
        settings.llm_provider,
        settings.llm_model,
        lane or "",
        config.generation.effort,
    )


def request_view(request: dict) -> dict:
    """Compare observable request fields without logging private prompt or routing data."""
    advertisement = request["native_tool_advertisement"]
    return {
        "route": (request["provider"], request["base_url"], request["model"]),
        "transport": request["transport_mode"],
        "effort": request["effort_wire_outcome"],
        "lane": advertised_lane(advertisement),
        "tools": advertisement["request_fields"],
        "acceptance": request["tool_acceptance"]["mode"],
        "messages": request["messages"],
    }


def run_trial(case: Case, variant: Variant) -> tuple[Trial, dict]:
    with tempfile.TemporaryDirectory(prefix="toas-eval-") as tmp:
        root = Path(tmp)
        hidden = root / ".toas"
        hidden.mkdir()
        for name in (".toas/config.toml", "toas.toml"):
            if Path(name).is_file():
                shutil.copyfile(name, root / name)
        session = hidden / "session.md"
        journal = hidden / "events.jsonl"
        session.write_bytes(case.transcript)
        journal.write_bytes(case.journal)
        before = read_logical_history(str(journal))
        command = [sys.executable, "-m", "toas", "step", "1", "--session", ".toas/session.md"]
        options = {"cwd": root, "env": variant.env, "capture_output": True}
        preview = subprocess.run([*command, "--preview-request"], **options)
        if preview.returncode:
            return Trial("invalid", "preview failed"), {}
        request = json.loads(preview.stdout)
        if request.get("phase") != "infer" or request.get("native_tool_advertisement", {}).get(
            "error"
        ):
            return Trial("invalid", "no eligible request"), {}
        if (request["base_url"], request["provider"]) != (variant.endpoint, variant.provider):
            return Trial("invalid", "branch changed endpoint or provider"), {}
        view = request_view(request)
        if tool := case.expect.get("tool"):
            if view["lane"] == "native" and tool not in advertised_tools(
                request["native_tool_advertisement"]
            ):
                return Trial(
                    "invalid", "expected tool unavailable, check native_tools and profile"
                ), {}
            if view["lane"] == "none" or view["acceptance"] not in {
                "both",
                "native" if view["lane"] == "native" else "text",
            }:
                return Trial("invalid", "action lane disabled, check model_tool_acceptance"), {}
        result = subprocess.run(command, **options)
        after = read_logical_history(str(journal))
        if after[: len(before)] != before or session.read_bytes() != case.transcript:
            return Trial("invalid", "prefix changed"), {}
        trial = grade(case.expect, after[len(before) :], result.returncode)
        if trial.requested and (
            trial.requested != request["model"]
            or trial.lane != advertised_lane(request["native_tool_advertisement"])
        ):
            return replace(trial, status="invalid", reason="request differs from preview"), {}
        return trial, view


def metric(trials: list[Trial], field: str) -> str:
    values = [getattr(trial, field) for trial in trials if getattr(trial, field) is not None]
    return f"{median(values):g} ({len(values)}/{len(trials)})" if values else "n/a"


def report(trials: list[Trial]) -> str:
    count = len(trials)
    passed = sum(t.status == "pass" for t in trials)
    errors = sum(t.status == "ingress" for t in trials)
    invalid = sum(t.status == "invalid" for t in trials)
    return (
        f"pass {passed / count:.0%}  ingress {errors / count:.0%}  invalid {invalid}/{count}"
        f"  tokens {metric(trials, 'tokens')}  ms {metric(trials, 'duration')}"
    )


def describe(trial: Trial, variant: Variant) -> str:
    notes = []
    if trial.requested and trial.requested != variant.model:
        notes.append("model override masked")
    if trial.lane and variant.lane and trial.lane != variant.lane:
        notes.append("lane override masked")
    if trial.effort and trial.effort != variant.effort:
        notes.append("effort override masked")
    if trial.status != "pass":
        notes.append(trial.reason)
    return trial.status + (f" ({', '.join(notes)})" if notes else "")


def run(cases: list[Case], variants: list[Variant], repeats: int) -> int:
    results = [[] for _ in variants]
    for case in cases:
        for repeat in range(1, repeats + 1):
            row = []
            views = []
            for variant, trials in zip(variants, results, strict=True):
                trial, view = run_trial(case, variant)
                views.append(view)
                trials.append(trial)
                row.append(describe(trial, variant))
            if len(views) == 2 and views[0] and views[0] == views[1]:
                row.append("same previewed request")
            print(f"case {case.label} run {repeat}  " + " | ".join(row))
    for index, (requested, trials) in enumerate(zip(variants, results, strict=True)):
        print(
            f"{'AB'[index]}  configured={requested.model} lane={requested.lane or 'auto'} effort={requested.effort}"
        )
        identities = {(t.requested, t.served, t.lane, t.effort) for t in trials if t.requested}
        for model, served, lane, effort in sorted(identities):
            print(f"  requested={model} served={served or 'unknown'} lane={lane} effort={effort}")
        print("  " + report(trials))
    return int(any(t.status == "invalid" for trials in results for t in trials))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("cases"))
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("A", "B"))
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    paths = sorted(args.cases.glob("*/case.yaml"))
    if (args.cases / "case.yaml").is_file():
        paths = [args.cases / "case.yaml"]
    if not paths:
        parser.error("no case.yaml found")
    try:
        cases = [
            load_case(
                path, path.parent.name if args.cases == parser.get_default("cases") else str(index)
            )
            for index, path in enumerate(paths, 1)
        ]
        variants = [variant(path) for path in args.compare or [None]]
        return run(cases, variants, args.repeat)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, yaml.YAMLError):
        parser.error("invalid case, configuration or TOAS output; see evals/README.md")


if __name__ == "__main__":
    sys.exit(main())
