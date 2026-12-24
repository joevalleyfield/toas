"""Command-line entry points for an offline permission handoff."""

from __future__ import annotations

import argparse
from pathlib import Path

from .decision_messages import DecisionTransport, ExecutableDecisionTransport, LocalDecisionInbox
from .graph import read_log
from .runtime.command_decision_handoff import (
    adopt_decision_reply,
    publish_transcript_decision,
    start_command_decision,
    wait_for_decision_reply,
)
from .runtime.request_ops import resolve_events_path, resolve_session_path


def run_cli_decision(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="toas decision")
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--session", type=Path, help="working transcript path")
    parser.add_argument(
        "--live-executable", help="path to the standalone agent-messaging executable"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser(
        "start", help="take bounded steps, adopt the denial, and publish a request"
    ).add_argument(
        "count",
        type=int,
    )
    actions.add_parser("publish", help="retry delivery for the adopted pause").add_argument("id")
    actions.add_parser(
        "adopt", help="poll and append a decision reply to the working transcript"
    ).add_argument("id")
    wait = actions.add_parser(
        "wait", help="wait for and adopt a decision reply, then return control"
    )
    wait.add_argument("id")
    wait.add_argument("--poll-interval", type=float, default=2.0, metavar="SECONDS")
    wait.add_argument("--timeout", type=float, metavar="SECONDS")
    reply = actions.add_parser("reply", help="answer a bundled local inbox request")
    reply.add_argument("id")
    reply.add_argument("choice", choices=("allow", "deny"))
    args = parser.parse_args(argv)

    try:
        if args.action == "reply":
            if args.live_executable:
                raise ValueError("answer live requests through their messaging channel")
            LocalDecisionInbox(args.state_dir).reply(args.id, args.choice)
            print(f"{args.id}: replied {args.choice}")
            return

        events = resolve_events_path()
        session = args.session or resolve_session_path(read_log(str(events)))
        transport: DecisionTransport = (
            ExecutableDecisionTransport(args.state_dir, executable=args.live_executable)
            if args.live_executable
            else LocalDecisionInbox(args.state_dir)
        )
        if args.action == "adopt":
            print(
                f"{args.id}: {adopt_decision_reply(session=session, decision_id=args.id, transport=transport)}"
            )
            return

        if args.action == "wait":
            wait_status = wait_for_decision_reply(
                session=session,
                decision_id=args.id,
                transport=transport,
                poll_interval=args.poll_interval,
                timeout=args.timeout,
            )
            print(f"{args.id}: {wait_status}")
            if wait_status == "timed out":
                raise SystemExit(2)
            return

        decision_id: str
        if args.action == "start":
            if args.count < 1:
                raise ValueError("step count must be a positive integer")
            outcome = start_command_decision(session=session, max_turns=args.count)
            if outcome.stop_reason == "generation_error":
                raise SystemExit(outcome.error)
            if outcome.command_decision_id is None:
                print(outcome.stop_reason)
                return
            decision_id = outcome.command_decision_id
            print(f"{decision_id}: pause adopted in {session}", flush=True)
        else:
            decision_id = args.id
        publish_transcript_decision(
            session=session,
            events=events,
            decision_id=decision_id,
            transport=transport,
        )
        print(f"{decision_id}: awaiting reply")
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
