#!/usr/bin/env python3
"""
jj_scratch.py - Manage Jujutsu scratch workspaces (repo, harness, or tmp scratch space).

Provides zero-collision, isolated working copies attached to the parent jj repo.

New workspaces are not colocated with git by default (`jj workspace add --no-colocate`):
no git worktree is created, so nothing is written under the source repo's
`.git/worktrees/`, which sandboxes commonly protect. Pass `--colocate` to get a git
worktree as well.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys


def run_cmd(
    cmd: list[str], cwd: str | None = None, check: bool = True
) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and res.returncode != 0:
        err = res.stderr.strip() or res.stdout.strip()
        raise RuntimeError(f"Command failed ({' '.join(cmd)}): {err}")
    return res


def get_repo_root() -> str:
    res = run_cmd(["jj", "root"], check=False)
    if res.returncode != 0:
        print("Error: Not in a Jujutsu repository (jj root failed).", file=sys.stderr)
        sys.exit(1)
    return res.stdout.strip()


def repo_gitignores(repo_root: str, name: str) -> bool:
    """True if the repo's .gitignore lists `name` as a top-level directory (e.g. /.workspaces/)."""
    path = os.path.join(repo_root, ".gitignore")
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as f:
        return any(line.strip().strip("/") == name for line in f)


def _ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def find_default_scratch_base(repo_root: str) -> str:
    """Pick the parent directory for a new workspace, most-preferred first.

    1. $JJ_SCRATCH_DIR, if set: an explicit operator choice always wins.
    2. The repo's own .workspaces/ directory, when the repo gitignores it.
    3. The harness's scratch area (Antigravity conversation scratch).
    4. $TMPDIR/jj-scratch/<repo>: a sandboxed shell's $TMPDIR is normally writable to it.
    5. /tmp/jj-scratch/<repo>: last resort only.
    Pass --dir to bypass this search entirely.
    """
    env_dir = os.environ.get("JJ_SCRATCH_DIR")
    if env_dir:
        return _ensure_dir(os.path.abspath(os.path.expanduser(env_dir)))

    if repo_gitignores(repo_root, ".workspaces"):
        return _ensure_dir(os.path.join(repo_root, ".workspaces"))

    if "ANTIGRAVITY_SCRATCH_DIR" in os.environ:
        return _ensure_dir(os.path.join(os.environ["ANTIGRAVITY_SCRATCH_DIR"], "workspaces"))

    conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
    app_data = os.environ.get(
        "ANTIGRAVITY_APP_DATA_DIR", os.path.expanduser("~/.gemini/antigravity")
    )
    if conv_id:
        return _ensure_dir(os.path.join(app_data, "brain", conv_id, "scratch", "workspaces"))

    repo_name = os.path.basename(repo_root)
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        return _ensure_dir(os.path.join(tmpdir, "jj-scratch", repo_name))
    return _ensure_dir(os.path.join("/tmp", "jj-scratch", repo_name))


def _parse_varint(data: bytes, offset: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while offset < len(data):
        b = data[offset]
        offset += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            break
        shift += 7
    return val, offset


def registered_workspaces(repo_root: str) -> list[str]:
    """Names of the workspaces jj currently tracks.

    The workspace_store index keeps entries for forgotten workspaces, so it is only a
    path lookup; this list is the authority on which workspaces exist.
    """
    res = run_cmd(["jj", "workspace", "list", "-T", 'name ++ "\\n"'], cwd=repo_root)
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def parse_workspace_index(repo_root: str) -> dict[str, str]:
    """Parse .jj/repo/workspace_store/index to get workspace name -> absolute directory.

    Includes forgotten workspaces; filter with registered_workspaces().
    """
    index_path = os.path.join(repo_root, ".jj", "repo", "workspace_store", "index")
    if not os.path.isfile(index_path):
        return {}

    workspaces: dict[str, str] = {}
    with open(index_path, "rb") as f:
        data = f.read()

    repo_dir = os.path.join(repo_root, ".jj", "repo")
    offset = 0
    try:
        while offset < len(data):
            tag_wire, offset = _parse_varint(data, offset)
            field_num = tag_wire >> 3
            wire_type = tag_wire & 7
            if wire_type == 2:  # length-delimited
                length, offset = _parse_varint(data, offset)
                sub_data = data[offset : offset + length]
                offset += length
                if field_num == 1:  # workspace entry
                    sub_off = 0
                    name = None
                    path = None
                    while sub_off < len(sub_data):
                        stag, sub_off = _parse_varint(sub_data, sub_off)
                        snum = stag >> 3
                        swire = stag & 7
                        if swire == 2:
                            slen, sub_off = _parse_varint(sub_data, sub_off)
                            val = sub_data[sub_off : sub_off + slen].decode(errors="ignore")
                            sub_off += slen
                            if snum == 1:
                                name = val
                            elif snum == 2:
                                path = val
                        elif swire == 0:
                            _, sub_off = _parse_varint(sub_data, sub_off)
                        else:
                            break
                    if name and path:
                        workspaces[name] = os.path.abspath(os.path.join(repo_dir, path))
            elif wire_type == 0:
                _, offset = _parse_varint(data, offset)
            else:
                break
    except Exception:
        pass

    return workspaces


def cmd_create(args: argparse.Namespace) -> None:
    repo_root = get_repo_root()
    name = args.name
    rev = args.rev or "@-"

    if name in registered_workspaces(repo_root):
        where = parse_workspace_index(repo_root).get(name, "(path unknown)")
        print(f"Error: Workspace '{name}' already exists at {where}.", file=sys.stderr)
        sys.exit(1)

    if args.dir:
        target_dir = os.path.abspath(args.dir)
    else:
        base_dir = find_default_scratch_base(repo_root)
        target_dir = os.path.join(base_dir, name)

    if os.path.exists(target_dir) and os.listdir(target_dir):
        print(
            f"Error: Target directory '{target_dir}' already exists and is not empty.",
            file=sys.stderr,
        )
        sys.exit(1)

    colocate_flag = "--colocate" if args.colocate else "--no-colocate"
    print(f"Creating jj workspace '{name}' at:\n  {target_dir}")
    print(f"Parent revision: {rev}")
    print(f"Git worktree: {'yes' if args.colocate else 'no'} ({colocate_flag})")

    try:
        run_cmd(
            ["jj", "workspace", "add", target_dir, "--name", name, "-r", rev, colocate_flag],
            cwd=repo_root,
        )
    except RuntimeError as exc:
        if os.path.isdir(target_dir) and not os.listdir(target_dir):
            os.rmdir(target_dir)
        print(f"Error: {exc}", file=sys.stderr)
        if args.colocate and "Operation not permitted" in str(exc):
            print(
                "Hint: --colocate writes the source repo's .git/worktrees/, which a sandbox "
                "may block. Omit --colocate, or retry with the host's approval mechanism.",
                file=sys.stderr,
            )
        sys.exit(1)

    change_res = run_cmd(
        [
            "jj",
            "-R",
            target_dir,
            "log",
            "-r",
            "@",
            "--no-graph",
            "-T",
            'change_id.shortest() ++ " (" ++ commit_id.shortest() ++ ")"',
        ],
        cwd=repo_root,
        check=False,
    )
    change_info = change_res.stdout.strip() if change_res.returncode == 0 else "unknown"
    script = os.path.abspath(__file__)

    print("\nWorkspace ready!")
    print(f"  Working copy commit: {name}@ ({change_info})")
    print(f"  Path: {target_dir}")
    print("\nTo operate inside it:")
    print(f"  cd {target_dir}")
    print(f"  # or: jj -R {target_dir} <command>")
    print("\nTo tear down when finished:")
    print(f"  python3 {script} forget {name} --delete")


def cmd_list(args: argparse.Namespace) -> None:
    repo_root = get_repo_root()
    ws_paths = parse_workspace_index(repo_root)

    print(f"Jujutsu workspaces for repo: {repo_root}\n")
    print(f"{'NAME':<20} {'EXISTS':<8} {'PATH':<50}")
    print(f"{'-' * 18} {'-' * 6} {'-' * 48}")

    for ws_name in registered_workspaces(repo_root):
        path = ws_paths.get(ws_name, "(path unknown)")
        exists = "yes" if os.path.isdir(path) else "MISSING"
        print(f"{ws_name:<20} {exists:<8} {path:<50}")


def cmd_forget(args: argparse.Namespace) -> None:
    repo_root = get_repo_root()
    name = args.name
    ws_paths = parse_workspace_index(repo_root)
    path = ws_paths.get(name)

    print(f"Forgetting workspace '{name}'...")
    run_cmd(["jj", "workspace", "forget", name], cwd=repo_root)

    if args.delete and path and os.path.isdir(path):
        print(f"Removing directory: {path}")
        shutil.rmtree(path, ignore_errors=True)

    print(f"Workspace '{name}' forgotten successfully.")


def cmd_prune(args: argparse.Namespace) -> None:
    repo_root = get_repo_root()
    ws_paths = parse_workspace_index(repo_root)
    pruned = 0

    print("Checking for orphaned/missing workspaces...")
    for name in registered_workspaces(repo_root):
        path = ws_paths.get(name)
        if name == "default" or path is None:
            continue
        if not os.path.isdir(path):
            print(f"  Orphaned: '{name}' -> {path} does not exist.")
            if not args.dry_run:
                run_cmd(["jj", "workspace", "forget", name], cwd=repo_root)
                print(f"    Forgot '{name}'.")
            pruned += 1

    if pruned == 0:
        print("No orphaned workspaces found.")
    else:
        action = "Found" if args.dry_run else "Pruned"
        print(f"\n{action} {pruned} orphaned workspace(s).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Jujutsu scratch workspaces.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_create = subparsers.add_parser("create", help="Create a new scratch workspace")
    p_create.add_argument("name", help="Name for the new workspace (e.g. spike, test-runner)")
    p_create.add_argument("-r", "--rev", help="Parent revision for the workspace (default: @-)")
    p_create.add_argument(
        "-d", "--dir", help="Explicit target directory (default: see find_default_scratch_base)"
    )
    p_create.add_argument(
        "--colocate",
        action="store_true",
        help="Also create a git worktree (writes the source repo's .git/worktrees/)",
    )
    p_create.set_defaults(func=cmd_create)

    p_list = subparsers.add_parser("list", help="List registered workspaces and check paths")
    p_list.set_defaults(func=cmd_list)

    p_forget = subparsers.add_parser(
        "forget", help="Forget a workspace and optionally delete directory"
    )
    p_forget.add_argument("name", help="Workspace name to forget")
    p_forget.add_argument(
        "--delete", action="store_true", help="Delete the workspace directory from disk"
    )
    p_forget.set_defaults(func=cmd_forget)

    p_prune = subparsers.add_parser(
        "prune", help="Prune all workspaces whose directories no longer exist"
    )
    p_prune.add_argument(
        "--dry-run", action="store_true", help="Report missing workspaces without forgetting them"
    )
    p_prune.set_defaults(func=cmd_prune)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
