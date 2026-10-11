import subprocess

import pytest

from harness.workspace import WorkspaceError, diff_dirs, export_commit, snapshot


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "README.md").write_text("hello\n")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "start"], check=True)
    commit = subprocess.run(
        git[:3] + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    return repo, commit


def test_export_commit_without_git_folder(git_repo, tmp_path):
    repo, commit = git_repo
    workspace = tmp_path / "workspace"

    export_commit(repo, commit, workspace)

    assert (workspace / "calc.py").read_text().startswith("def add")
    assert not (workspace / ".git").exists()


def test_export_ignores_uncommitted_changes(git_repo, tmp_path):
    repo, commit = git_repo
    (repo / "calc.py").write_text("changed locally\n")

    export_commit(repo, commit, tmp_path / "workspace")

    assert "return a - b" in (tmp_path / "workspace" / "calc.py").read_text()


def test_unknown_commit_raises(git_repo, tmp_path):
    repo, _ = git_repo
    with pytest.raises(WorkspaceError, match="cannot export"):
        export_commit(repo, "0" * 40, tmp_path / "workspace")


def test_diff_shows_changed_added_and_removed_files(git_repo, tmp_path):
    repo, commit = git_repo
    before, after = tmp_path / "before", tmp_path / "after"
    export_commit(repo, commit, before)
    snapshot(before, after)

    (after / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (after / "new.py").write_text("x = 1\n")
    (after / "README.md").unlink()

    changed, diff = diff_dirs(before, after)

    assert changed == ["README.md", "calc.py", "new.py"]
    assert "-    return a - b" in diff
    assert "+    return a + b" in diff
    assert "+++ b/new.py" in diff


def test_diff_ignores_cache_folders(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    (after / "__pycache__").mkdir(parents=True)
    (after / "__pycache__" / "calc.pyc").write_bytes(b"\x00")

    assert diff_dirs(before, after) == ([], "")


def test_diff_marks_binary_files(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    (before / "data.db").write_bytes(b"\xff\x00")
    (after / "data.db").write_bytes(b"\xff\x01")

    changed, diff = diff_dirs(before, after)

    assert changed == ["data.db"]
    assert "Binary file data.db changed" in diff


def test_diff_does_not_follow_symlinks(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret\n")
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    (after / "link.txt").symlink_to(secret)

    changed, diff = diff_dirs(before, after)

    assert changed == ["link.txt"]
    assert "top secret" not in diff
