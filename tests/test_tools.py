import pytest

from harness.tools import RepoTools, ToolError


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "README.md").write_text("hello\n")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("secret\n")
    return root


@pytest.fixture
def tools(repo):
    return RepoTools(repo)


def test_list_files_skips_git(tools):
    result = tools.list_files()
    assert "pkg/calc.py" in result
    assert "README.md" in result
    assert ".git" not in result


def test_read_file(tools):
    assert "return a - b" in tools.read_file("pkg/calc.py")


def test_search_finds_line(tools):
    assert "pkg/calc.py:2: return a - b" in tools.search("a - b")


def test_edit_file_changes_content(tools, repo):
    tools.edit_file("pkg/calc.py", "a - b", "a + b")
    assert "return a + b" in (repo / "pkg" / "calc.py").read_text()


def test_edit_rejects_missing_text(tools):
    with pytest.raises(ToolError, match="not found"):
        tools.edit_file("pkg/calc.py", "does not exist", "x")


@pytest.mark.parametrize("bad", ["../outside.txt", "/etc/passwd", "pkg/../../outside.txt"])
def test_rejects_paths_outside_repo(tools, bad):
    with pytest.raises(ToolError, match="outside"):
        tools.read_file(bad)


def test_rejects_symlink_escape(tools, repo, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    (repo / "link.txt").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(ToolError, match="outside"):
        tools.read_file("link.txt")


def test_rejects_git_dir(tools):
    with pytest.raises(ToolError, match="not allowed"):
        tools.read_file(".git/config")


def test_read_line_range(repo):
    (repo / "lines.txt").write_text("".join(f"line {i}\n" for i in range(1, 11)))
    result = RepoTools(repo).read_file("lines.txt", start_line=3, end_line=4)
    assert result.startswith("line 3\nline 4\n")
    assert "[showing lines 3-4 of 10" in result


def test_large_file_is_shortened_at_a_whole_line(repo):
    (repo / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 1001)))
    result = RepoTools(repo, max_read_chars=100).read_file("big.txt")
    assert result.startswith("line 1\n")
    assert "call read_file with start_line=" in result


def test_invalid_line_range(tools):
    with pytest.raises(ToolError, match="invalid line range"):
        tools.read_file("pkg/calc.py", start_line=50)
