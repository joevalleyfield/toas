#!/usr/bin/env python3
"""Validate TOAS release artifact consistency across version, git tag, notes, and review records.

Checks alignment with ``docs/release-process.md`` and ``docs/releases/README.md``:
- Release version matches ``EPOCH.MAJOR.MINOR.PATCH[-rN]`` (no ``v`` prefix).
- ``pyproject.toml`` declares a static package version or derives it with
  setuptools-scm (pass ``--require-package-version-match`` to check the
  checkout package version against the requested release).
- Git tag exactly matches the release version (and no ``v<version>`` alias exists).
- ``docs/releases/<version>.md`` exists with exact filename, ``# TOAS <version>``
  H1 heading, valid ``Release date: YYYY-MM-DD`` line, and non-empty body.
- ``tasks/recurring/runs/`` contains a consistent release-review record referencing
  the release version and notes path.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import tomllib

from setuptools_scm import get_version

REPO_ROOT = Path(__file__).resolve().parent.parent
NON_RELEASE_TAG_PREFIXES = ("archive/",)
RELEASE_VERSION_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-r[1-9]\d*)?$"
)
RELEASE_DATE_RE = re.compile(r"^Release date:\s*(\d{4}-\d{2}-\d{2})\s*$")
OUTCOME_RE = re.compile(r"^Outcome:\s*`?(cut|deferred|skipped)`?\s*$", re.IGNORECASE)
TAG_FIELD_RE = re.compile(
    r"^(?:Git tag|Candidate version and Git tag):\s*`?([^`\s]+)`?\s*$",
    re.IGNORECASE,
)
VERSION_FIELD_RE = re.compile(
    r"^(?:Candidate version|Candidate version and Git tag):\s*`?([^`\s]+)`?\s*$",
    re.IGNORECASE,
)
NOTES_FIELD_RE = re.compile(r"^Release notes:\s*(.+?)\s*$", re.IGNORECASE)
NOTES_PATH_RE = re.compile(r"docs/releases/([^\s)`\"']+?\.md)")


@dataclass(frozen=True)
class ReleaseValidationReport:
    version: str
    ok: bool
    package_version: str | None
    tag_present: bool
    notes_path: str
    notes_date: str | None
    review_records: tuple[str, ...]
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["review_records"] = list(self.review_records)
        data["errors"] = list(self.errors)
        data["warnings"] = list(self.warnings)
        return data


def is_valid_release_version(version: str) -> bool:
    """Return True iff ``version`` matches TOAS ``EPOCH.MAJOR.MINOR.PATCH[-rN]``."""
    return bool(RELEASE_VERSION_RE.match(version))


def is_non_release_tag(tag: str) -> bool:
    """Return True for non-release archival tags excluded from release checks."""
    return tag.startswith(NON_RELEASE_TAG_PREFIXES)


def git_command(repo_root: Path, *args: str) -> list[str]:
    """Return a git command targeting ``repo_root`` or its backing ``jj git root``."""
    if not (repo_root / ".git").exists() and (repo_root / ".jj").is_dir():
        proc = subprocess.run(
            ["jj", "git", "root"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return ["git", "--git-dir", proc.stdout.strip(), *args]
    return ["git", *args]


def _git_tags(repo_root: Path) -> list[str]:
    output = subprocess.check_output(
        git_command(repo_root, "tag", "--sort=creatordate"),
        cwd=repo_root,
        text=True,
    )
    return [line.strip() for line in output.splitlines() if line.strip()]


def list_release_tags(repo_root: Path = REPO_ROOT) -> list[str]:
    """Return git tags ordered by creatordate, excluding non-release ``archive/*`` tags."""
    return [tag for tag in _git_tags(repo_root) if not is_non_release_tag(tag)]


def read_package_version(repo_root: Path) -> tuple[str | None, str | None]:
    """Resolve the static or setuptools-scm package version in the checkout.

    Returns ``(version, error_message)``.
    """
    pyproject_path = repo_root / "pyproject.toml"
    if not pyproject_path.is_file():
        return None, "pyproject.toml is missing"
    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return None, f"failed to parse pyproject.toml: {exc}"
    project = data.get("project")
    if not isinstance(project, dict):
        return None, "pyproject.toml is missing [project] table"
    version = project.get("version")
    if "version" in project.get("dynamic", []):
        scm_config = data.get("tool", {}).get("setuptools_scm")
        if version is not None or not isinstance(scm_config, dict):
            return None, "dynamic project.version requires [tool.setuptools_scm] and no static version"
        try:
            return get_version(root=str(repo_root), **scm_config), None
        except (LookupError, TypeError, ValueError) as exc:
            return None, f"failed to resolve setuptools-scm package version: {exc}"
    if not isinstance(version, str) or not version.strip():
        return None, "pyproject.toml is missing a non-empty [project].version"
    return version.strip(), None


def _validate_release_notes(
    repo_root: Path,
    version: str,
    errors: list[str],
) -> tuple[str, str | None]:
    rel_notes_path = f"docs/releases/{version}.md"
    releases_dir = repo_root / "docs" / "releases"
    notes_path = releases_dir / f"{version}.md"

    exact_entries = (
        {entry.name for entry in releases_dir.iterdir()} if releases_dir.is_dir() else set()
    )
    if f"{version}.md" not in exact_entries or not notes_path.is_file():
        errors.append(f"missing release notes file: {rel_notes_path}")
        return rel_notes_path, None

    lines = notes_path.read_text(encoding="utf-8").splitlines()
    h1_line = next(
        (line.strip() for line in lines if line.strip().startswith("# ") and not line.strip().startswith("## ")),
        None,
    )
    expected_h1 = f"# TOAS {version}"
    if h1_line != expected_h1:
        errors.append(
            f"{rel_notes_path}: expected H1 heading {expected_h1!r}, found {h1_line!r}"
        )

    notes_date: str | None = None
    for line in lines[:10]:
        match = RELEASE_DATE_RE.match(line.strip())
        if match:
            candidate_date = match.group(1)
            try:
                datetime.date.fromisoformat(candidate_date)
            except ValueError:
                errors.append(f"{rel_notes_path}: invalid Release date {candidate_date!r}")
            else:
                notes_date = candidate_date
            break
    if notes_date is None and not any("invalid Release date" in err for err in errors):
        errors.append(f"{rel_notes_path}: missing 'Release date: YYYY-MM-DD' line")

    body_lines = [
        line.strip()
        for line in lines
        if line.strip()
        and line.strip() != h1_line
        and not RELEASE_DATE_RE.match(line.strip())
    ]
    if not body_lines:
        errors.append(f"{rel_notes_path}: release notes body is empty")

    return rel_notes_path, notes_date


def _find_review_records(
    repo_root: Path,
    version: str,
    errors: list[str],
    warnings: list[str],
    *,
    require_review_record: bool,
) -> tuple[str, ...]:
    runs_dir = repo_root / "tasks" / "recurring" / "runs"
    expected_notes_rel = f"docs/releases/{version}.md"
    matches: list[str] = []

    if runs_dir.is_dir():
        for path in sorted(runs_dir.glob("*release-review*.md")):
            lines = path.read_text(encoding="utf-8").splitlines()
            header = lines[:20]
            outcome: str | None = None
            recorded_tag: str | None = None
            recorded_version: str | None = None
            referenced_notes: list[str] = []

            for raw_line in header:
                line = raw_line.strip()
                if outcome is None and (m := OUTCOME_RE.match(line)):
                    outcome = m.group(1).lower()
                if recorded_tag is None and (m := TAG_FIELD_RE.match(line)):
                    recorded_tag = m.group(1)
                if recorded_version is None and (m := VERSION_FIELD_RE.match(line)):
                    recorded_version = m.group(1)
                if m := NOTES_FIELD_RE.match(line):
                    referenced_notes.extend(NOTES_PATH_RE.findall(m.group(1)))

            rel = path.relative_to(repo_root).as_posix()
            references_version = (
                recorded_tag == version
                or recorded_version == version
                or f"{version}.md" in referenced_notes
            )
            if not references_version:
                continue

            matches.append(rel)
            if outcome == "cut":
                if recorded_tag and recorded_tag != version:
                    errors.append(
                        f"{rel}: recorded Git tag {recorded_tag!r} does not match {version!r}"
                    )
                if not referenced_notes:
                    errors.append(
                        f"{rel}: cut review record is missing a reference to {expected_notes_rel}"
                    )
                elif f"{version}.md" not in referenced_notes:
                    found = ", ".join(f"docs/releases/{name}" for name in referenced_notes)
                    errors.append(
                        f"{rel}: referenced release notes ({found}) do not match {expected_notes_rel}"
                    )

    if not matches:
        message = f"no release-review run record found for {version} under tasks/recurring/runs/"
        if require_review_record:
            errors.append(message)
        else:
            warnings.append(message)

    return tuple(matches)


def validate_release(
    version: str,
    *,
    repo_root: Path = REPO_ROOT,
    require_tag: bool = False,
    require_package_version_match: bool = False,
    require_review_record: bool = False,
    tags: set[str] | None = None,
    package_version_result: tuple[str | None, str | None] | None = None,
) -> ReleaseValidationReport:
    """Validate release artifacts for ``version`` against TOAS release policy."""
    errors: list[str] = []
    warnings: list[str] = []

    if not is_valid_release_version(version):
        errors.append(
            f"invalid release version {version!r}: expected EPOCH.MAJOR.MINOR.PATCH[-rN] with no 'v' prefix"
        )

    package_version, pkg_err = package_version_result if package_version_result is not None else read_package_version(repo_root)
    if pkg_err is not None:
        errors.append(pkg_err)
    elif package_version not in {version, version.replace("-r", ".post")}:
        msg = f"pyproject.toml version {package_version!r} differs from release version {version!r}"
        if require_package_version_match:
            errors.append(msg)
        else:
            warnings.append(
                f"{msg} (independent by default; pass --require-package-version-match to enforce)"
            )

    tag_set = tags if tags is not None else set(list_release_tags(repo_root))
    tag_present = version in tag_set
    if f"v{version}" in tag_set:
        errors.append(
            f"prefixed git tag 'v{version}' exists; TOAS policy requires exact tag {version!r}"
        )
    if not tag_present:
        if require_tag:
            errors.append(f"missing git tag: {version}")
        else:
            warnings.append(f"git tag {version!r} is not created yet (pre-tag candidate)")

    notes_path, notes_date = _validate_release_notes(repo_root, version, errors)
    review_records = _find_review_records(
        repo_root,
        version,
        errors,
        warnings,
        require_review_record=require_review_record,
    )

    return ReleaseValidationReport(
        version=version,
        ok=not errors,
        package_version=package_version,
        tag_present=tag_present,
        notes_path=notes_path,
        notes_date=notes_date,
        review_records=review_records,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def discover_release_versions(repo_root: Path = REPO_ROOT) -> list[str]:
    """Return all release versions seen in release git tags or ``docs/releases/*.md``."""
    tags = list_release_tags(repo_root)
    releases_dir = repo_root / "docs" / "releases"
    note_stems = (
        sorted(p.stem for p in releases_dir.glob("*.md") if p.name != "README.md")
        if releases_dir.is_dir()
        else []
    )
    seen: list[str] = []
    for candidate in [*tags, *note_stems]:
        if candidate not in seen:
            seen.append(candidate)
    return seen


def validate_all_releases(
    *,
    repo_root: Path = REPO_ROOT,
    require_tag: bool = True,
    require_package_version_match: bool = False,
) -> list[ReleaseValidationReport]:
    """Validate every release git tag and release-note file in the repository."""
    tag_set = set(list_release_tags(repo_root))
    versions = discover_release_versions(repo_root)
    package_version_result = read_package_version(repo_root)
    return [
        validate_release(
            version,
            repo_root=repo_root,
            require_tag=require_tag,
            require_package_version_match=require_package_version_match,
            require_review_record=True,
            tags=tag_set,
            package_version_result=package_version_result,
        )
        for version in versions
    ]


def _format_report(report: ReleaseValidationReport) -> str:
    status = "OK" if report.ok else "FAILED"
    tag_state = "present" if report.tag_present else "absent"
    notes_detail = (
        f"{report.notes_path} (# TOAS {report.version}, {report.notes_date})"
        if report.notes_date
        else report.notes_path
    )
    review_detail = ", ".join(report.review_records) if report.review_records else "none"
    lines = [
        f"Release {report.version}: {status}",
        f"  pyproject.toml version: {report.package_version or 'missing'}",
        f"  git tag: {report.version} ({tag_state})",
        f"  release notes: {notes_detail}",
        f"  review record: {review_detail}",
    ]
    if report.errors:
        lines.append("  errors:")
        lines.extend(f"    - {err}" for err in report.errors)
    if report.warnings:
        lines.append("  notes:")
        lines.extend(f"    - {warn}" for warn in report.warnings)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version",
        default=None,
        help="Release version to validate (default: latest git tag).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Validate all git tags and docs/releases/*.md files.",
    )
    parser.add_argument(
        "--require-tag",
        action="store_true",
        help="Fail if the git tag does not exist yet.",
    )
    parser.add_argument(
        "--require-package-version-match",
        action="store_true",
        help="Fail if the checkout package version differs from the release version.",
    )
    parser.add_argument(
        "--require-review-record",
        action="store_true",
        help="Fail if no release-review run record references this version.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (default: current repository).",
    )
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    if args.all:
        reports = validate_all_releases(
            repo_root=repo_root,
            require_package_version_match=args.require_package_version_match,
        )
        if not reports:
            payload: dict[str, object] = {"ok": False, "error": "no releases found", "reports": []}
            print(json.dumps(payload, indent=2) if args.json else "Release validation: FAILED (no releases found)")
            return 1
        all_ok = all(r.ok for r in reports)
        if args.json:
            print(json.dumps({"ok": all_ok, "reports": [r.to_dict() for r in reports]}, indent=2))
        else:
            print("\n\n".join(_format_report(r) for r in reports))
        return 0 if all_ok else 1

    tags = list_release_tags(repo_root)
    version = args.version
    require_tag = args.require_tag
    if version is None:
        if not tags:
            msg = "no git tags exist yet; pass --version to validate a candidate release"
            print(json.dumps({"ok": False, "error": msg}, indent=2) if args.json else f"Release validation: FAILED ({msg})")
            return 1
        version = tags[-1]
        require_tag = True

    report = validate_release(
        version,
        repo_root=repo_root,
        require_tag=require_tag,
        require_package_version_match=args.require_package_version_match,
        require_review_record=args.require_review_record,
        tags=set(tags),
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(_format_report(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
