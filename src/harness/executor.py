import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CommandResult:
    command: list[str]
    exit_code: int | None  # None if the command timed out or could not start
    output: str
    timed_out: bool = False
    duration: float = 0.0
    container: str = ""

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


@dataclass
class Executor:
    workspace: Path
    image: str = "docker.io/library/python:3.12-slim"
    timeout: int = 120
    memory: str = "1g"
    cpus: str = "2"
    pids_limit: int = 256
    # host path -> container path, mounted read-only (e.g. the acceptance check)
    read_only_mounts: dict[str, str] = field(default_factory=dict)

    def build_command(self, argv: list[str], name: str) -> list[str]:
        workspace = Path(self.workspace).resolve()
        command = [
            "podman", "run", "--rm",
            "--name", name,
            "--network=none",
            "--cap-drop=all",
            "--security-opt=no-new-privileges",
            "--read-only",
            f"--memory={self.memory}",
            f"--cpus={self.cpus}",
            f"--pids-limit={self.pids_limit}",
            "--userns=keep-id",
            "-e", "HOME=/tmp",
            "-e", "PYTHONDONTWRITEBYTECODE=1",  # no stale .pyc after same-size edits
            "-v", f"{workspace}:/work:Z",
            "-w", "/work",
        ]
        for host, container in self.read_only_mounts.items():
            command += ["-v", f"{Path(host).resolve()}:{container}:ro,Z"]
        return command + [self.image, *argv]

    def run(self, argv: list[str], timeout: int | None = None) -> CommandResult:
        if not isinstance(argv, list) or not argv or not all(isinstance(part, str) for part in argv):
            raise ValueError("argv must be a non-empty list of strings")

        timeout = timeout or self.timeout
        name = f"harness-{uuid.uuid4().hex[:12]}"
        start = time.monotonic()

        try:
            process = subprocess.Popen(
                self.build_command(argv, name),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
        except FileNotFoundError:
            return CommandResult(argv, None, "podman is not installed", container=name)

        try:
            output, _ = process.communicate(timeout=timeout)
            return CommandResult(
                argv, process.returncode, output,
                duration=time.monotonic() - start, container=name,
            )
        except KeyboardInterrupt:  # Ctrl+C: stop the container too, then stop the harness
            self.stop(name)
            process.kill()
            raise
        except subprocess.TimeoutExpired:
            self.stop(name)
            process.kill()
            output, _ = process.communicate()
            output += f"\n[command timed out after {timeout}s and was stopped]"
            return CommandResult(
                argv, None, output, timed_out=True,
                duration=time.monotonic() - start, container=name,
            )

    @staticmethod
    def stop(name: str) -> None:
        """Remove the container and every process inside it."""
        subprocess.run(
            ["podman", "rm", "--force", "--time", "0", name],
            capture_output=True,
        )
