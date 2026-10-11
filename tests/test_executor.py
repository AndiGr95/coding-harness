import shutil
import subprocess

import pytest

from harness.executor import Executor

needs_podman = pytest.mark.skipif(
    shutil.which("podman") is None, reason="podman not installed"
)


@pytest.fixture
def executor(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return Executor(workspace=workspace, timeout=30)


def test_build_command_is_restricted(executor):
    command = executor.build_command(["python", "-V"], "test-name")
    assert "--network=none" in command
    assert "--cap-drop=all" in command
    assert "--read-only" in command
    assert command[-2:] == ["python", "-V"]


def test_rejects_shell_string(executor):
    with pytest.raises(ValueError):
        executor.run("rm -rf /")


@needs_podman
def test_successful_command(executor):
    result = executor.run(["python", "-c", "print('hello')"])
    assert result.passed
    assert result.exit_code == 0
    assert "hello" in result.output


@needs_podman
def test_failed_command_keeps_exit_code_and_output(executor):
    result = executor.run(["python", "-c", "import sys; print('boom'); sys.exit(3)"])
    assert not result.passed
    assert result.exit_code == 3
    assert "boom" in result.output


@needs_podman
def test_writes_land_in_workspace(executor):
    executor.run(["python", "-c", "open('made.txt', 'w').write('x')"])
    assert (executor.workspace / "made.txt").read_text() == "x"


@needs_podman
def test_host_files_are_not_visible(executor, tmp_path):
    secret = tmp_path / "secret.txt"  # outside the workspace
    secret.write_text("top secret")
    result = executor.run(["cat", str(secret)])
    assert not result.passed
    assert "top secret" not in result.output


@needs_podman
def test_no_network(executor):
    code = "import socket; socket.create_connection(('1.1.1.1', 80), 2)"
    result = executor.run(["python", "-c", code])
    assert not result.passed


@needs_podman
def test_timeout_stops_container_and_children(executor):
    result = executor.run(["sh", "-c", "sleep 100 & sleep 100"], timeout=2)

    assert result.timed_out
    assert not result.passed
    assert "timed out" in result.output
    assert result.duration < 15

    leftover = subprocess.run(
        ["podman", "ps", "-a", "--filter", f"name={result.container}", "--format", "{{.Names}}"],
        capture_output=True, text=True,
    )
    assert leftover.stdout.strip() == ""
