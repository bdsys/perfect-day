"""The GitHub check "Row in title" (tracker row 172): scripts/ci/pr_title.py."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "ci" / "pr_title.py"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-title.yml"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="module")
def checkout(tmp_path_factory) -> Path:
    """What GitHub gives the check: a shallow checkout of one commit, without `backlog`."""
    top = tmp_path_factory.mktemp("title")
    seed = top / "seed"
    (seed / "items").mkdir(parents=True)
    git(top, "init", "-q", "-b", "backlog", str(seed))
    for name in ("35", "129", "172", "AI-3"):
        (seed / f"items/{name}.md").write_text("x")
    git(seed, "add", ".")
    git(seed, "commit", "-qm", "backlog")
    git(seed, "checkout", "-q", "--orphan", "main")
    git(seed, "rm", "-rqf", ".")
    (seed / "code.txt").write_text("code")
    git(seed, "add", ".")
    git(seed, "commit", "-qm", "code")
    work = top / "work"
    url = seed.as_uri()
    git(top, "clone", "-q", "--depth=1", "--single-branch", "-b", "main", url, str(work))
    return work


def check(cwd: Path, title: str, author: str = "someone") -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        cwd=cwd,
        env={**os.environ, "PR_TITLE": title, "PR_AUTHOR": author},
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    "title",
    [
        "Safeguards (row 172)",
        "Production project (rows 35, 129)",
        "Recaps (row AI-3)",
        "Fix a typo (no row)",
    ],
)
def test_passes(checkout, title):
    r = check(checkout, title)
    assert r.returncode == 0, r.stdout + r.stderr


def test_by_hand_in_a_full_checkout_it_changes_nothing(checkout, tmp_path):
    """Once it cut the history of the repository it ran in, which all worktrees share."""
    seed = checkout.parent / "seed"
    git(seed, "branch", "-f", "older", "backlog")
    git(seed, "checkout", "-q", "backlog")
    git(seed, "commit", "-q", "--allow-empty", "-m", "second")
    git(seed, "checkout", "-q", "main")
    work = tmp_path / "full"
    git(tmp_path, "clone", "-q", seed.as_uri(), str(work))
    (work / "deep").mkdir()
    r = check(work / "deep", "Safeguards (row 172)")  # and from a subfolder
    assert r.returncode == 0, r.stdout
    assert not (work / ".git" / "shallow").exists()


def test_the_update_robot_needs_no_row(checkout):
    title = "build(deps): Bump lucide-react from 1.94.0 to 1.96.0"
    assert check(checkout, title, "dependabot[bot]").returncode == 0
    assert check(checkout, title, "dependabot").returncode == 1


@pytest.mark.parametrize(
    ("title", "says"),
    [
        ("Fix a typo", "(no row)"),
        ("", "(no row)"),
        ("Safeguards (row 1720)", "1720"),
        ("Both (rows 172, 999)", "999"),
        ("A typo and a wrong row (row 999) (no row)", "999"),
    ],
)
def test_fails_and_says_what_to_do(checkout, title, says):
    r = check(checkout, title)
    assert r.returncode == 1
    assert says in r.stdout
    assert "Traceback" not in r.stderr


def test_fails_when_the_backlog_cannot_be_read(checkout, tmp_path):
    """Passing here would let every wrong row through unseen."""
    git(tmp_path, "init", "-q")
    git(tmp_path, "remote", "add", "origin", str(tmp_path / "nowhere"))
    r = check(tmp_path, "Safeguards (row 172)")
    assert r.returncode == 1
    assert "Run this check again" in r.stdout
    assert "nowhere" in r.stdout  # and what git said, or a lasting fault can't be found
    assert sum(line.startswith("::") for line in r.stdout.splitlines()) == 1


def test_says_which_rows_it_read(checkout):
    """So that a title read differently than it was meant shows in the log."""
    assert "35, 129" in check(checkout, "Production project (rows 129, 35)").stdout


def test_a_title_cannot_give_github_commands(checkout):
    """Lines that start with :: are commands to GitHub Actions."""
    r = check(checkout, "x\n::add-mask::a\r\n::error::b (row 999)")
    assert r.returncode == 1
    lines = r.stdout.splitlines()
    assert [line for line in lines if line.startswith("::")] == lines[:1]


def test_every_file_it_loads_is_python_3_12():
    """GitHub's Python. Our formatter writes 3.14: it drops the brackets in `except (A, B):`."""
    api = ROOT / "apps" / "api" / "app"
    for path in (
        SCRIPT,
        api / "__init__.py",
        api / "admin" / "__init__.py",
        api / "admin" / "backlog_report.py",
        api / "admin" / "backlog_files.py",
    ):
        ast.parse(path.read_text(encoding="utf-8"), str(path), feature_version=(3, 12))


def test_workflow():
    text = WORKFLOW.read_text(encoding="utf-8")
    flow = yaml.safe_load(text)
    on = flow[True]  # YAML reads the key `on` as true
    assert set(on) == {"pull_request"}
    # `edited`: a corrected title is checked again. `synchronize`: a required check has to
    # report on the newest commit.
    assert set(on["pull_request"]["types"]) == {"opened", "edited", "reopened", "synchronize"}
    assert "paths" not in on["pull_request"]
    assert flow["permissions"] == {"contents": "read"}
    (job,) = flow["jobs"].values()
    assert job["name"] == "Row in title"  # the name main's rule asks for
    assert "if" not in job
    for step in job["steps"]:
        assert "${{" not in step.get("run", ""), "the title is untrusted: pass it in env"
