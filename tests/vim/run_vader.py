"""Bounded per-file runner for retained pure-VimScript Vader unit specs."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TIMEOUT_S = 5.0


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


def _vim_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _vim_rtp_escape(path: Path) -> str:
    return path.as_posix().replace("\\", "\\\\").replace(",", "\\,").replace(" ", "\\ ")


def _extract_vader_summary(output: str) -> str:
    lines = output.splitlines()
    start = next(
        (idx for idx, line in enumerate(lines) if "Starting Vader:" in line),
        None,
    )
    relevant = lines[start:] if start is not None else lines[-30:]
    return "\n".join(relevant).strip()


def run_vader_specs(
    specs: list[Path],
    *,
    root: Path,
    vader_dir: Path,
    vim_bin: str = "vim",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> VaderSpecResult:
    """Run one or more .vader files in a single isolated, bounded Vim -Es process."""
    assert specs, "specs must be non-empty"
    resolved = [s.resolve() for s in specs]
    spec_args: list[str] = []
    for spec_resolved in resolved:
        try:
            spec_args.append(spec_resolved.relative_to(root).as_posix())
        except ValueError:
            spec_args.append(spec_resolved.as_posix())

    cmd = [
        vim_bin,
        "-Nu",
        "NONE",
        "-n",
        "-i",
        "NONE",
        "-Es",
        "-c",
        f"let g:toas_test_root = {_vim_single_quote(root.as_posix())}",
        "-c",
        f"set rtp^={_vim_rtp_escape(vader_dir)},{_vim_rtp_escape(root)}",
        "-c",
        "runtime! plugin/vader.vim",
        "-c",
        "source vim/plugin/toas.vim",
        "-c",
        "Vader! " + " ".join(spec_args),
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed_s = time.monotonic() - t0
        out = (exc.stderr or "") + ("\n" + exc.stdout if exc.stdout else "")
        return VaderSpecResult(
            spec=resolved[0],
            status="TIMEOUT",
            elapsed_s=elapsed_s,
            returncode=None,
            output=_extract_vader_summary(
                out.decode("utf-8", errors="replace") if isinstance(out, bytes) else out
            ),
        )

    elapsed_s = time.monotonic() - t0
    combined = (proc.stderr or "") + ("\n" + proc.stdout if proc.stdout else "")
    status = "PASS" if proc.returncode == 0 else "FAIL"
    return VaderSpecResult(
        spec=resolved[0],
        status=status,
        elapsed_s=elapsed_s,
        returncode=proc.returncode,
        output=_extract_vader_summary(combined),
    )


def run_vader_spec(
    spec: Path,
    *,
    root: Path,
    vader_dir: Path,
    vim_bin: str = "vim",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> VaderSpecResult:
    """Run a single .vader file in an isolated, bounded Vim -Es process."""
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
    resolved_vim = vim_bin or os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    target_specs = specs if specs is not None else discover_vader_specs(resolved_root)
    return [
        run_vader_spec(
            spec,
            root=resolved_root,
            vader_dir=resolved_vader,
            vim_bin=resolved_vim,
            timeout_s=timeout_s,
        )
        for spec in target_specs
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run retained TOAS Vim Vader specs per-file with strict timeouts."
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
        "--timeout-s", type=float, default=DEFAULT_TIMEOUT_S, help="Per-file timeout in seconds."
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
    print(
        f"\nVader summary: {passed}/{len(results)} passed in {total_s:.2f}s (timeout={args.timeout_s:.1f}s/file)"
    )
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
