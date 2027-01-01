from __future__ import annotations

import atexit
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import release_tripwire  # noqa: E402
import scaffold_release_review  # noqa: E402
import validate_release  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        validate_release.git_command(repo, *args),
        cwd=repo,
        text=True,
    ).strip()


_TEMPLATE_GIT_REPO: Path | None = None


def _get_template_git_repo() -> Path:
    global _TEMPLATE_GIT_REPO
    if _TEMPLATE_GIT_REPO is not None and _TEMPLATE_GIT_REPO.exists():
        return _TEMPLATE_GIT_REPO
    tmpdir = Path(tempfile.mkdtemp(prefix="toas-rel-tpl-"))
    atexit.register(shutil.rmtree, tmpdir, True)
    repo = tmpdir / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test Operator")
    _git(repo, "config", "user.email", "operator@example.com")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "toas"\nversion = "0.1.0"\n',
        encoding="utf-8",
        newline="\n",
    )
    _git(repo, "add", "pyproject.toml")
    _git(repo, "commit", "-m", "chore: init repo")
    _TEMPLATE_GIT_REPO = repo
    return repo


def _init_repo(
    tmp_path: Path,
    *,
    package_version: str = "0.1.0",
) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(_get_template_git_repo(), repo)
    if package_version != "0.1.0":
        (repo / "pyproject.toml").write_text(
            f'[project]\nname = "toas"\nversion = "{package_version}"\n',
            encoding="utf-8",
            newline="\n",
        )
        _git(repo, "add", "pyproject.toml")
        _git(repo, "commit", "--amend", "-m", "chore: init repo")
    return repo


def _write_release_notes(
    repo: Path,
    version: str,
    *,
    heading: str | None = None,
    date_line: str | None = "Release date: 2026-12-17",
    body: str = "## Highlights\n\n- Added release helpers.\n",
) -> Path:
    path = repo / "docs" / "releases" / f"{version}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    parts = [heading if heading is not None else f"# TOAS {version}", ""]
    if date_line is not None:
        parts.extend([date_line, ""])
    if body:
        parts.append(body.rstrip("\n"))
    path.write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")
    return path


def _write_review_record(
    repo: Path,
    date_str: str,
    content: str,
) -> Path:
    path = (
        repo / "tasks" / "recurring" / "runs" / f"{date_str}-release-review-weekly-tagged-lane.md"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("0.0.0.0", True),
        ("0.0.7.0", True),
        ("1.2.3.4", True),
        ("1.0.3.2-r1", True),
        ("1.0.3.2-r12", True),
        ("v0.0.7.0", False),
        ("0.1.0", False),
        ("01.0.0.0", False),
        ("1.0.3.2-r0", False),
        ("1.0.3.2-rc1", False),
        ("", False),
    ],
)
def test_is_valid_release_version(version: str, expected: bool) -> None:
    assert validate_release.is_valid_release_version(version) is expected


def test_validate_release_happy_path_and_strict_package_match(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "toas"\nversion = "0.0.1.0"\n',
        encoding="utf-8",
        newline="\n",
    )
    _write_release_notes(repo, "0.0.1.0")
    _write_review_record(
        repo,
        "2026-12-17",
        (
            "# Release Review Weekly Tagged Lane: 2026-12-17\n\n"
            "Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`\n"
            "Outcome: `cut`\n"
            "Candidate version: `0.0.1.0`\n"
            "Git tag: `0.0.1.0`\n"
            "Release notes: `docs/releases/0.0.1.0.md`\n"
        ),
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: cut 0.0.1.0")
    _git(repo, "tag", "0.0.1.0")

    report = validate_release.validate_release(
        "0.0.1.0",
        repo_root=repo,
        require_tag=True,
        require_package_version_match=True,
        require_review_record=True,
    )
    assert report.ok is True
    assert report.errors == ()
    assert report.warnings == ()
    assert report.package_version == "0.0.1.0"
    assert report.tag_present is True
    assert report.notes_date == "2026-12-17"
    assert report.review_records == (
        "tasks/recurring/runs/2026-12-17-release-review-weekly-tagged-lane.md",
    )


def test_dynamic_package_version_matches_release_tag_in_checkout(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    project = repo / "pyproject.toml"
    project.write_text(
        '[project]\nname = "toas"\ndynamic = ["version"]\n[tool.setuptools_scm]\n', encoding="utf-8"
    )
    _write_release_notes(repo, "0.0.1.0")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "build: derive version")
    _git(repo, "tag", "0.0.1.0")

    tagged = validate_release.validate_release(
        "0.0.1.0", repo_root=repo, require_tag=True, require_package_version_match=True
    )
    assert tagged.ok and tagged.package_version == "0.0.1.0"
    assert tagged.tag_present

    _git(repo, "commit", "--allow-empty", "-m", "fix: after release")
    advanced = validate_release.validate_release(
        "0.0.1.0", repo_root=repo, require_tag=True, require_package_version_match=True
    )
    assert not advanced.ok and advanced.tag_present
    assert advanced.package_version.startswith("0.0.1.1.dev1")
    assert any("differs from release version" in error for error in advanced.errors)

    _write_release_notes(repo, "0.0.1.0-r1")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fix: revised release")
    _git(repo, "tag", "0.0.1.0-r1")
    revised = validate_release.validate_release(
        "0.0.1.0-r1", repo_root=repo, require_tag=True, require_package_version_match=True
    )
    assert revised.ok and revised.package_version == "0.0.1.0.post1"

    project.write_text('[project]\nname = "toas"\ndynamic = ["version"]\n', encoding="utf-8")
    malformed = validate_release.validate_release("0.0.1.0", repo_root=repo)
    assert not malformed.ok
    assert any("requires [tool.setuptools_scm]" in error for error in malformed.errors)


def test_validate_release_accepts_combined_header_and_markdown_link(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, package_version="0.1.0")
    _write_release_notes(repo, "0.0.7.0")
    _write_review_record(
        repo,
        "2026-12-15",
        (
            "# Release review for 2026-12-15\n\n"
            "Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`  \n"
            "Outcome: `cut`  \n"
            "Candidate version and Git tag: `0.0.7.0`  \n"
            "Release notes: [TOAS 0.0.7.0](../../../docs/releases/0.0.7.0.md)\n"
        ),
    )
    _git(repo, "tag", "0.0.7.0")

    report = validate_release.validate_release(
        "0.0.7.0",
        repo_root=repo,
        require_tag=True,
        require_review_record=True,
    )
    assert report.ok is True
    assert report.errors == ()
    assert any("differs from release version" in w for w in report.warnings)

    strict = validate_release.validate_release(
        "0.0.7.0",
        repo_root=repo,
        require_tag=True,
        require_package_version_match=True,
        require_review_record=True,
    )
    assert strict.ok is False
    assert any("pyproject.toml version" in err for err in strict.errors)


def test_validate_release_detects_missing_and_mismatched_artifacts(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, package_version="0.1.0")
    _write_release_notes(
        repo,
        "0.0.2.0",
        heading="# TOAS 0.0.1.0",
        date_line="Release date: 2026-02-30",
        body="",
    )
    _write_review_record(
        repo,
        "2026-12-17",
        (
            "# Release Review Weekly Tagged Lane: 2026-12-17\n\n"
            "Outcome: `cut`\n"
            "Candidate version: `0.0.2.0`\n"
            "Git tag: `0.0.9.9`\n"
            "Release notes: `docs/releases/0.0.9.9.md`\n"
        ),
    )
    _git(repo, "tag", "v0.0.2.0")

    report = validate_release.validate_release(
        "0.0.2.0",
        repo_root=repo,
        require_tag=True,
        require_review_record=True,
    )
    assert report.ok is False
    joined = "\n".join(report.errors)
    assert "prefixed git tag 'v0.0.2.0'" in joined
    assert "missing git tag: 0.0.2.0" in joined
    assert "expected H1 heading '# TOAS 0.0.2.0'" in joined
    assert "invalid Release date '2026-02-30'" in joined
    assert "release notes body is empty" in joined
    assert "recorded Git tag '0.0.9.9' does not match '0.0.2.0'" in joined
    assert "referenced release notes (docs/releases/0.0.9.9.md) do not match" in joined


def test_validate_release_missing_pyproject_and_invalid_version(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "pyproject.toml").unlink()

    report = validate_release.validate_release("v0.0.1.0", repo_root=repo)
    assert report.ok is False
    joined = "\n".join(report.errors)
    assert "invalid release version 'v0.0.1.0'" in joined
    assert "pyproject.toml is missing" in joined
    assert "missing release notes file: docs/releases/v0.0.1.0.md" in joined


def test_validate_release_cli_all_and_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    assert validate_release.main(["--repo-root", str(repo), "--all", "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False

    _write_release_notes(repo, "0.0.1.0")
    _write_review_record(
        repo,
        "2026-12-17",
        (
            "# Release Review Weekly Tagged Lane: 2026-12-17\n\n"
            "Outcome: `cut`\n"
            "Candidate version: `0.0.1.0`\n"
            "Git tag: `0.0.1.0`\n"
            "Release notes: `docs/releases/0.0.1.0.md`\n"
        ),
    )
    _git(repo, "tag", "0.0.1.0")
    # Also create an orphan release note with no tag.
    _write_release_notes(repo, "0.0.2.0")

    rc_latest = validate_release.main(["--repo-root", str(repo), "--json"])
    latest_payload = json.loads(capsys.readouterr().out)
    assert rc_latest == 0
    assert latest_payload["version"] == "0.0.1.0"
    assert latest_payload["ok"] is True

    rc_all = validate_release.main(["--repo-root", str(repo), "--all", "--json"])
    all_payload = json.loads(capsys.readouterr().out)
    assert rc_all == 1
    assert all_payload["ok"] is False
    by_version = {item["version"]: item for item in all_payload["reports"]}
    assert by_version["0.0.1.0"]["ok"] is True
    assert by_version["0.0.2.0"]["ok"] is False
    assert any("missing git tag: 0.0.2.0" in e for e in by_version["0.0.2.0"]["errors"])


def _is_shallow_without_tags(repo: Path) -> bool:
    tags = _git(repo, "tag")
    if tags:
        return False
    return _git(repo, "rev-parse", "--is-shallow-repository") == "true"


def test_validate_all_releases_passes_on_real_repo() -> None:
    require_tag = not _is_shallow_without_tags(REPO_ROOT)
    reports = validate_release.validate_all_releases(
        repo_root=REPO_ROOT,
        require_tag=require_tag,
    )
    assert len(reports) >= 8
    failures = [(report.version, report.errors) for report in reports if not report.ok]
    assert not failures, f"Release validation failures (require_tag={require_tag}): {failures}"


def test_validate_all_releases_can_skip_tag_requirement_for_shallow_checkouts(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path)
    _write_release_notes(repo, "0.0.1.0")
    _write_review_record(
        repo,
        "2026-12-17",
        (
            "# Release Review Weekly Tagged Lane: 2026-12-17\n\n"
            "Outcome: `cut`\n"
            "Candidate version: `0.0.1.0`\n"
            "Git tag: `0.0.1.0`\n"
            "Release notes: `docs/releases/0.0.1.0.md`\n"
        ),
    )

    strict = validate_release.validate_all_releases(repo_root=repo, require_tag=True)
    assert len(strict) == 1
    assert strict[0].ok is False
    assert any("missing git tag: 0.0.1.0" in err for err in strict[0].errors)

    relaxed = validate_release.validate_all_releases(repo_root=repo, require_tag=False)
    assert len(relaxed) == 1
    assert relaxed[0].ok is True
    assert relaxed[0].errors == ()


def test_scaffold_release_review_cut_and_roundtrip_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, "tag", "0.0.1.0")

    closed_task = repo / "tasks" / "closed" / "261217-sample.md"
    closed_task.parent.mkdir(parents=True, exist_ok=True)
    closed_task.write_text("# Sample Task\n", encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: add sample feature")

    rc = scaffold_release_review.main(
        [
            "--repo-root",
            str(repo),
            "--version",
            "0.0.2.0",
            "--date",
            "2026-12-17",
            "--write",
        ]
    )
    assert rc == 0
    written_rel = capsys.readouterr().out.strip()
    assert written_rel == "tasks/recurring/runs/2026-12-17-release-review-weekly-tagged-lane.md"

    target = repo / written_rel
    raw_bytes = target.read_bytes()
    assert b"\r\n" not in raw_bytes
    text = raw_bytes.decode("utf-8")
    assert "# Release Review Weekly Tagged Lane: 2026-12-17" in text
    assert "Outcome: `cut`" in text
    assert "Candidate version: `0.0.2.0`" in text
    assert "Git tag: `0.0.2.0`" in text
    assert "Release notes: `docs/releases/0.0.2.0.md`" in text
    assert "Since `0.0.1.0`" in text
    assert "1 commits (1 `feat`/`fix`, 1 closed tasks)" in text
    assert "cross-platform check gate across Linux, macOS, and Windows" in text

    # Refuses to overwrite without --force.
    rc_dup = scaffold_release_review.main(
        [
            "--repo-root",
            str(repo),
            "--version",
            "0.0.2.0",
            "--date",
            "2026-12-17",
            "--write",
        ]
    )
    assert rc_dup == 1
    assert "already exists" in capsys.readouterr().err

    # Overwrites cleanly with --force.
    rc_force = scaffold_release_review.main(
        [
            "--repo-root",
            str(repo),
            "--version",
            "0.0.2.0",
            "--date",
            "2026-12-17",
            "--write",
            "--force",
        ]
    )
    assert rc_force == 0
    capsys.readouterr()

    # Round-trip: pair with matching release notes and verify validate_release accepts it.
    _write_release_notes(repo, "0.0.2.0")
    report = validate_release.validate_release(
        "0.0.2.0",
        repo_root=repo,
        require_review_record=True,
    )
    assert report.ok is True
    assert report.review_records == (written_rel,)


def test_scaffold_release_review_deferred_and_no_tags(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    rc = scaffold_release_review.main(
        [
            "--repo-root",
            str(repo),
            "--outcome",
            "deferred",
            "--version",
            "0.0.1.0",
            "--date",
            "2026-12-17",
            "--reason",
            "Waiting on release debt gate",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Outcome: `deferred`" in out
    assert "Reason: Waiting on release debt gate" in out
    assert "No prior release tag exists yet" in out
    assert "## Follow-Up" in out
    assert "Git tag:" not in out


def test_scaffold_release_review_rejects_bad_inputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    rc = scaffold_release_review.main(
        ["--repo-root", str(repo), "--version", "v0.0.1.0", "--date", "2026-12-17"]
    )
    assert rc == 2
    assert "invalid release version" in capsys.readouterr().err

    rc_date = scaffold_release_review.main(
        ["--repo-root", str(repo), "--version", "0.0.1.0", "--date", "not-a-date"]
    )
    assert rc_date == 2
    assert "error:" in capsys.readouterr().err


def test_release_tripwire_accepts_repo_root(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    no_tags = release_tripwire.evaluate_tripwire(repo_root=repo)
    assert no_tags["due"] is True
    assert no_tags["last_tag"] is None

    _git(repo, "tag", "0.0.0.0")
    result = release_tripwire.evaluate_tripwire(repo_root=repo)
    assert result["last_tag"] == "0.0.0.0"
    assert result["due"] is False
    assert result["burndown"] is None


def test_archive_tags_are_excluded_from_release_discovery_validation_and_tripwire(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    _write_release_notes(repo, "0.0.1.0")
    _write_review_record(
        repo,
        "2026-12-17",
        (
            "# Release Review Weekly Tagged Lane: 2026-12-17\n\n"
            "Outcome: `cut`\n"
            "Candidate version: `0.0.1.0`\n"
            "Git tag: `0.0.1.0`\n"
            "Release notes: `docs/releases/0.0.1.0.md`\n"
        ),
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: cut 0.0.1.0")
    _git(repo, "tag", "0.0.1.0")
    _git(repo, "commit", "--allow-empty", "-m", "chore: post-release snapshot")
    _git(repo, "tag", "-a", "archive/push-mlpszprtmspr", "-m", "archive snapshot")

    assert validate_release.discover_release_versions(repo) == ["0.0.1.0"]
    reports = validate_release.validate_all_releases(repo_root=repo, require_tag=True)
    assert [r.version for r in reports] == ["0.0.1.0"]
    assert all(r.ok for r in reports)

    rc = validate_release.main(["--repo-root", str(repo), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["version"] == "0.0.1.0"
    assert payload["ok"] is True

    tripwire = release_tripwire.evaluate_tripwire(repo_root=repo)
    assert tripwire["last_tag"] == "0.0.1.0"
