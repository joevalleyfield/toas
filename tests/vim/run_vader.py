"""Portable batched runner for retained pure-VimScript Vader unit specs.

Executes one or more `.vader` files inside a single headless `vim -es -S`
process (no PTY, no `/dev/stderr`, no `Vader!` stderr redirection), resetting
timers, tabs, windows, buffers, and syntax between specs and collecting
per-spec JSON results via `writefile()`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class VaderSpecResult:
    spec: Path
    status: str  # "PASS", "FAIL", or "TIMEOUT"
    elapsed_s: float
    returncode: int | None
    output: str


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_vader_dir(root: Path, explicit: str | None = None) -> Path:
    raw = explicit or os.environ.get("TOAS_VADER_DIR", "")
    if raw:
        return Path(raw).expanduser().resolve()
    return root / "tests" / "vendor" / "vader.vim"


def resolve_vim_bin(vim_bin: str | None = None) -> str:
    resolved = vim_bin or os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    if resolved == "vim":
        resolved = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    if os.name == "nt":
        resolved = shutil.which(resolved) or resolved
    return resolved


def _vim_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _vim_rtp_escape(path: Path) -> str:
    return path.as_posix().replace("\\", "\\\\").replace(",", "\\,").replace(" ", "\\ ")


def _build_vim_argv(vim_bin: str, script_path: Path) -> list[str]:
    argv = [
        vim_bin,
        "-Nu",
        "NONE",
        "-n",
        "-i",
        "NONE",
        "-es",
        "-S",
        script_path.as_posix(),
    ]
    if os.name == "nt" and vim_bin.lower().endswith((".bat", ".cmd")):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", *argv]
    return argv


def _format_entry_output(entry: dict[str, Any]) -> str:
    parts: list[str] = []
    if entry.get("exception"):
        parts.append(f"Exception: {entry['exception']} ({entry.get('throwpoint', '')})")
    errors = entry.get("errors")
    if isinstance(errors, list) and errors:
        for err in errors:
            if isinstance(err, dict):
                fname = err.get("filename", entry.get("spec", ""))
                lnum = err.get("lnum", 0)
                text = err.get("text", "")
                parts.append(f"{fname}:{lnum}: {text}")
    report = str(entry.get("report", "") or "").strip()
    if report:
        parts.append(report)
    return "\n".join(parts).strip()


def run_vader_batch(
    specs: Sequence[Path],
    *,
    root: Path,
    vader_dir: Path,
    vim_bin: str = "vim",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[VaderSpecResult]:
    """Run one or more `.vader` files in a single headless `vim -es -S` process."""
    assert specs, "specs must be non-empty"
    resolved_root = root.resolve()
    resolved_vader = vader_dir.resolve()
    resolved_vim = resolve_vim_bin(vim_bin)
    resolved_specs = [s.resolve() for s in specs]

    spec_args = [spec.as_posix() for spec in resolved_specs]

    with tempfile.TemporaryDirectory(prefix="toas-vader-") as td:
        tdp = Path(td)
        # Specs source vim/ relative to cwd. Keep that layout without exposing
        # the checkout's journal to mocked step and recovery requests.
        shutil.copytree(resolved_root / "vim", tdp / "vim")
        manifest_path = tdp / "specs.json"
        out_path = tdp / "results.json"
        runner_script = tdp / "runner.vim"

        manifest_path.write_text(json.dumps(spec_args), encoding="utf-8", newline="\n")

        runner_lines = [
            "set nocompatible",
            "set hidden",
            "set noswapfile",
            "set shortmess+=I",
            f"let g:toas_test_root = {_vim_single_quote(resolved_root.as_posix())}",
            f"set rtp^={_vim_rtp_escape(resolved_vader)},{_vim_rtp_escape(resolved_root)}",
            "runtime! plugin/vader.vim",
            "source vim/plugin/toas.vim",
            "",
            "function! s:reset_between() abort",
            "  silent! call timer_stopall()",
            "  silent! tabonly!",
            "  silent! only!",
            "  for l:b in range(1, bufnr('$'))",
            "    if bufexists(l:b)",
            "      silent! execute 'bwipeout! ' . l:b",
            "    endif",
            "  endfor",
            "  enew!",
            "  silent! syntax off",
            "  set nocompatible hidden noswapfile shortmess+=I",
            "  let g:toas_watch_poll_sleep_ms = 1",
            "endfunction",
            "",
            f"let s:manifest_path = {_vim_single_quote(manifest_path.as_posix())}",
            f"let s:out_path = {_vim_single_quote(out_path.as_posix())}",
            'let s:specs = json_decode(join(readfile(s:manifest_path), "\\n"))',
            "let s:results = []",
            "for s:spec in s:specs",
            "  call s:reset_between()",
            "  let s:t0 = reltime()",
            "  let s:entry = {'spec': s:spec, 'successful': 0, 'total': 0, 'success': 0, 'pending': 0, 'report': '', 'errors': [], 'exception': '', 'throwpoint': ''}",
            "  try",
            "    call vader#run(0, '-q', s:spec)",
            "    let s:res = get(g:, 'vader_result', {})",
            "    let s:entry.successful = get(s:res, 'successful', 0) ? 1 : 0",
            "    let s:entry.total = get(s:res, 'total', 0)",
            "    let s:entry.success = get(s:res, 'success', 0)",
            "    let s:entry.pending = get(s:res, 'pending', 0)",
            "    let s:entry.report = get(g:, 'vader_report', '')",
            "    let s:entry.errors = get(g:, 'vader_errors', [])",
            "  catch",
            "    let s:entry.exception = v:exception",
            "    let s:entry.throwpoint = v:throwpoint",
            "  endtry",
            "  let s:entry.elapsed_s = reltimefloat(reltime(s:t0))",
            "  call add(s:results, s:entry)",
            "endfor",
            "silent! call timer_stopall()",
            "call writefile([json_encode(s:results)], s:out_path)",
            "qa!",
        ]
        runner_script.write_text("\n".join(runner_lines) + "\n", encoding="utf-8", newline="\n")

        cmd = _build_vim_argv(resolved_vim, runner_script)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(tdp),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed_s = time.monotonic() - t0
            raw_err = exc.stderr or ""
            raw_out = exc.stdout or ""
            err_text = (
                raw_err.decode("utf-8", errors="replace") if isinstance(raw_err, bytes) else raw_err
            )
            out_text = (
                raw_out.decode("utf-8", errors="replace") if isinstance(raw_out, bytes) else raw_out
            )
            combined = (err_text + ("\n" + out_text if out_text else "")).strip()
            return [
                VaderSpecResult(
                    spec=spec,
                    status="TIMEOUT",
                    elapsed_s=elapsed_s,
                    returncode=None,
                    output=combined,
                )
                for spec in resolved_specs
            ]

        elapsed_s = time.monotonic() - t0
        if not out_path.exists():
            combined = ((proc.stderr or "") + ("\n" + proc.stdout if proc.stdout else "")).strip()
            return [
                VaderSpecResult(
                    spec=spec,
                    status="FAIL",
                    elapsed_s=elapsed_s,
                    returncode=proc.returncode,
                    output=combined or "Vader runner exited without writing results.json",
                )
                for spec in resolved_specs
            ]

        raw_entries = json.loads(out_path.read_text(encoding="utf-8").strip())
        results: list[VaderSpecResult] = []
        for idx, spec in enumerate(resolved_specs):
            if idx >= len(raw_entries) or not isinstance(raw_entries[idx], dict):
                results.append(
                    VaderSpecResult(
                        spec=spec,
                        status="FAIL",
                        elapsed_s=0.0,
                        returncode=proc.returncode,
                        output=f"Missing Vader result entry for {spec.name}",
                    )
                )
                continue
            entry = raw_entries[idx]
            ok = bool(entry.get("successful")) and not entry.get("exception")
            results.append(
                VaderSpecResult(
                    spec=spec,
                    status="PASS" if ok else "FAIL",
                    elapsed_s=float(entry.get("elapsed_s", 0.0)),
                    returncode=0 if ok else (proc.returncode or 1),
                    output=_format_entry_output(entry),
                )
            )
        return results


def run_vader_specs(
    specs: Sequence[Path],
    *,
    root: Path,
    vader_dir: Path,
    vim_bin: str = "vim",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> VaderSpecResult:
    """Run one or more `.vader` files in a single Vim process and return an aggregate result."""
    t0 = time.monotonic()
    batch = run_vader_batch(
        specs,
        root=root,
        vader_dir=vader_dir,
        vim_bin=vim_bin,
        timeout_s=timeout_s,
    )
    elapsed_s = time.monotonic() - t0
    failures = [r for r in batch if r.status != "PASS"]
    if not failures:
        summary = f"Passed {len(batch)}/{len(batch)} Vader specs in {elapsed_s:.2f}s"
        return VaderSpecResult(
            spec=batch[0].spec,
            status="PASS",
            elapsed_s=elapsed_s,
            returncode=0,
            output=summary,
        )
    status = "TIMEOUT" if any(r.status == "TIMEOUT" for r in failures) else "FAIL"
    details = "\n\n".join(
        f"=== {r.status}: {r.spec.name} ({r.elapsed_s:.2f}s) ===\n{r.output}" for r in failures
    )
    return VaderSpecResult(
        spec=failures[0].spec,
        status=status,
        elapsed_s=elapsed_s,
        returncode=failures[0].returncode,
        output=details,
    )


def run_vader_spec(
    spec: Path,
    *,
    root: Path,
    vader_dir: Path,
    vim_bin: str = "vim",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> VaderSpecResult:
    """Run a single `.vader` file in an isolated, bounded Vim -es process."""
    return run_vader_specs(
        [spec],
        root=root,
        vader_dir=vader_dir,
        vim_bin=vim_bin,
        timeout_s=timeout_s,
    )


def discover_vader_specs(root: Path, paths: list[str] | None = None) -> list[Path]:
    if paths:
        return [Path(p) for p in paths]
    return sorted((root / "tests" / "vim").glob("*.vader"))


def run_vader_suite(
    *,
    root: Path | None = None,
    specs: list[Path] | None = None,
    vader_dir: Path | None = None,
    vim_bin: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[VaderSpecResult]:
    resolved_root = (root or repo_root()).resolve()
    resolved_vader = (vader_dir or resolve_vader_dir(resolved_root)).resolve()
    resolved_vim = resolve_vim_bin(vim_bin)
    target_specs = specs if specs is not None else discover_vader_specs(resolved_root)
    if not target_specs:
        return []
    batch_timeout = max(timeout_s, 1.5 * len(target_specs))
    return run_vader_batch(
        target_specs,
        root=resolved_root,
        vader_dir=resolved_vader,
        vim_bin=resolved_vim,
        timeout_s=batch_timeout,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run retained TOAS Vim Vader specs in a portable headless Vim batch."
    )
    parser.add_argument(
        "specs", nargs="*", help="Optional .vader spec paths (defaults to all tests/vim/*.vader)."
    )
    parser.add_argument(
        "--vim-bin", default=None, help="Vim executable (defaults to TOAS_TEST_VIM_BIN or 'vim')."
    )
    parser.add_argument(
        "--vader-dir",
        default=None,
        help="Path to vader.vim checkout (defaults to TOAS_VADER_DIR or tests/vendor/vader.vim).",
    )
    parser.add_argument(
        "--timeout-s", type=float, default=DEFAULT_TIMEOUT_S, help="Batch timeout in seconds."
    )
    args = parser.parse_args(argv)

    root = repo_root()
    vader_dir = resolve_vader_dir(root, args.vader_dir)
    if not (vader_dir / "plugin" / "vader.vim").is_file():
        print(
            f"ERROR: vader.vim not found at {vader_dir} (run scripts/fetch_vader.sh or set TOAS_VADER_DIR).",
            file=sys.stderr,
        )
        return 2

    specs = discover_vader_specs(root, args.specs or None)
    if not specs:
        print("ERROR: no .vader specs found.", file=sys.stderr)
        return 2

    results = run_vader_suite(
        root=root,
        specs=specs,
        vader_dir=vader_dir,
        vim_bin=args.vim_bin,
        timeout_s=args.timeout_s,
    )
    total_s = sum(r.elapsed_s for r in results)
    failures: list[VaderSpecResult] = []
    for res in results:
        try:
            label = res.spec.relative_to(root).as_posix()
        except ValueError:
            label = res.spec.as_posix()
        print(f"{res.status:7s} {res.elapsed_s:5.2f}s  {label}")
        if res.status != "PASS":
            failures.append(res)

    for res in failures:
        print(f"\n--- {res.status}: {res.spec.name} (rc={res.returncode}) ---", file=sys.stderr)
        if res.output:
            print(res.output, file=sys.stderr)

    passed = len(results) - len(failures)
    print(f"\nVader summary: {passed}/{len(results)} passed in {total_s:.2f}s")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
