import difflib
import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

IGNORED = {"__pycache__", ".pytest_cache"}


class WorkspaceError(Exception):
    """The disposable copy could not be created."""


def export_commit(source: Path, commit: str, destination: Path) -> None:
    """Write the files of `commit` to `destination`, without the .git folder."""
    try:
        archive = subprocess.run(
            ["git", "-C", str(source), "archive", "--format=tar", commit],
            capture_output=True,
            check=True,
        ).stdout
    except FileNotFoundError:
        raise WorkspaceError("git is not installed")
    except subprocess.CalledProcessError as error:
        message = error.stderr.decode(errors="replace").strip()
        raise WorkspaceError(f"cannot export {commit} from {source}: {message}")

    destination.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(destination, filter="data")


def snapshot(source: Path, destination: Path) -> None:
    """Copy a folder, e.g. to remember the starting state for the diff."""
    shutil.copytree(source, destination, symlinks=True, ignore=shutil.ignore_patterns(*IGNORED))


def _files(root: Path) -> set[str]:
    files = set()
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if IGNORED & set(relative.parts):
            continue
        if path.is_symlink() or path.is_file():
            files.add(relative.as_posix())
    return files


def _read(path: Path) -> bytes | None:
    if path.is_symlink():  # never follow links: they could point at host files
        return f"symlink -> {os.readlink(path)}\n".encode()
    if path.is_file():
        return path.read_bytes()
    return None


def _lines(data: bytes | None) -> list[str]:
    if data is None:
        return []
    lines = data.decode("utf-8").splitlines(keepends=True)
    return [line if line.endswith("\n") else line + "\n" for line in lines]


def diff_dirs(before: Path, after: Path) -> tuple[list[str], str]:
    """Return the changed files and a unified diff between two folders."""
    changed = []
    chunks = []
    for name in sorted(_files(before) | _files(after)):
        old = _read(before / name)
        new = _read(after / name)
        if old == new:
            continue
        changed.append(name)
        try:
            old_lines, new_lines = _lines(old), _lines(new)
        except UnicodeDecodeError:
            chunks.append(f"Binary file {name} changed\n")
            continue
        chunks.extend(difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{name}" if old is not None else "/dev/null",
            tofile=f"b/{name}" if new is not None else "/dev/null",
        ))
    return changed, "".join(chunks)
