from pathlib import Path


class ToolError(Exception):
    """A tool request was rejected. The message is sent back to the model."""


class RepoTools:
    SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules"}

    def __init__(
        self,
        root: str | Path,
        max_read_chars: int = 7_000,
        max_results: int = 200,
    ):
        self.root = Path(root).resolve()
        self.max_read_chars = max_read_chars
        self.max_results = max_results

    def _resolve(self, path: str) -> Path:
        """Turn a model-supplied path into a safe absolute path inside the repo."""
        if not isinstance(path, str) or not path.strip():
            raise ToolError("path must be a non-empty string")

        # resolve() follows symlinks and removes "..", so escapes become visible here
        candidate = (self.root / path).resolve()
        if not candidate.is_relative_to(self.root):
            raise ToolError(f"path is outside the repository: {path}")

        parts = candidate.relative_to(self.root).parts
        if any(part in self.SKIP_DIRS for part in parts):
            raise ToolError(f"access to this path is not allowed: {path}")
        return candidate

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _iter_files(self, start: Path):
        if start.is_file():
            yield start
            return
        for path in sorted(start.rglob("*")):
            parts = path.relative_to(self.root).parts
            if any(part in self.SKIP_DIRS for part in parts):
                continue
            if path.is_file() and path.resolve().is_relative_to(self.root):
                yield path

    def list_files(self, path: str = ".") -> str:
        start = self._resolve(path)
        if not start.exists():
            raise ToolError(f"path does not exist: {path}")

        files = []
        for file in self._iter_files(start):
            if len(files) >= self.max_results:
                files.append(f"[list shortened to {self.max_results} entries]")
                break
            files.append(self._rel(file))
        return "\n".join(files) or "(no files)"

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        file = self._resolve(path)
        if not file.is_file():
            raise ToolError(f"not a file: {path}")

        lines = file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        total = len(lines)
        if start_line < 1 or (total and start_line > total) or (end_line and end_line < start_line):
            raise ToolError(f"invalid line range {start_line}-{end_line}; {path} has {total} lines")
        end = min(end_line or total, total)

        # Stop at a whole line before the size limit, so the model knows where to go on.
        shown, size = [], 0
        for line in lines[start_line - 1:end]:
            if shown and size + len(line) > self.max_read_chars:
                break
            shown.append(line)
            size += len(line)
        last = start_line - 1 + len(shown)

        text = "".join(shown)
        if last < total:
            text += (f"\n[showing lines {start_line}-{last} of {total}; "
                     f"call read_file with start_line={last + 1} to read more]")
        elif start_line > 1:
            text += f"\n[showing lines {start_line}-{last} of {total}]"
        return text

    def search(self, query: str, path: str = ".") -> str:
        if not isinstance(query, str) or not query:
            raise ToolError("query must be a non-empty string")
        start = self._resolve(path)
        if not start.exists():
            raise ToolError(f"path does not exist: {path}")

        matches = []
        for file in self._iter_files(start):
            try:
                lines = file.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue  # skip binary or unreadable files
            for number, line in enumerate(lines, start=1):
                if query in line:
                    if len(matches) >= self.max_results:
                        matches.append(f"[results shortened to {self.max_results} matches]")
                        return "\n".join(matches)
                    matches.append(f"{self._rel(file)}:{number}: {line.strip()}")
        return "\n".join(matches) or f"no matches for {query!r}"

    def edit_file(self, path: str, old: str, new: str) -> str:
        """Replace exactly one occurrence of `old` with `new`."""
        if not isinstance(old, str) or not isinstance(new, str):
            raise ToolError("old and new must be strings")
        if not old:
            raise ToolError("old must not be empty")

        file = self._resolve(path)
        if not file.is_file():
            raise ToolError(f"not a file: {path}")

        text = file.read_text(encoding="utf-8")
        count = text.count(old)
        if count == 0:
            raise ToolError(f"old text not found in {path}; read the file and copy it exactly")
        if count > 1:
            raise ToolError(f"old text occurs {count} times in {path}; include more surrounding lines")

        file.write_text(text.replace(old, new, 1), encoding="utf-8")
        return f"edited {path}"
