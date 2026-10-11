import shutil

import pytest

from harness.config import Task
from harness.executor import CommandResult, Executor
from harness.verification import CheckOutcome, all_passed, run_verification

needs_podman = pytest.mark.skipif(
    shutil.which("podman") is None, reason="podman not installed"
)


@pytest.fixture
def task(tmp_path):
    acceptance = tmp_path / "acceptance"
    acceptance.mkdir()
    (acceptance / "check.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.getcwd())  # import from the repository, not /acceptance\n"
        "import calc\n"
        "ok = calc.add(2, 3) == 5\n"
        "print('PASS' if ok else 'FAIL: add(2, 3) != 5')\n"
        "sys.exit(0 if ok else 1)\n"
    )
    return Task(
        name="t",
        repository="https://example.com/repo",
        commit="abc",
        source=tmp_path / "source",
        image="docker.io/library/python:3.12-slim",
        request="fix add",
        editable=["calc.py"],
        setup=[],
        checks={"imports": ["python", "-c", "import calc"]},
        acceptance={"add": ["python", "/acceptance/check.py"]},
        acceptance_dir=acceptance,
    )


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "workspace"
    path.mkdir()
    (path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    return path


def outcome(exit_code, timed_out=False):
    return CheckOutcome("c", "regression", CommandResult(["x"], exit_code, "", timed_out=timed_out))


def test_status_values():
    assert outcome(0).status == "PASS"
    assert outcome(1).status == "FAIL"
    assert outcome(None).status == "UNAVAILABLE"
    assert outcome(None, timed_out=True).status == "TIMEOUT"


def test_all_passed_needs_every_check():
    assert all_passed([outcome(0), outcome(0)])
    assert not all_passed([outcome(0), outcome(1)])
    assert not all_passed([outcome(0), outcome(None)])  # unavailable is not a pass
    assert not all_passed([])  # no checks is not a pass


@needs_podman
def test_acceptance_fails_on_buggy_code_and_passes_after_fix(task, workspace):
    executor = Executor(workspace=workspace, image=task.image, timeout=30)

    before = run_verification(task, executor)
    assert [(o.name, o.kind, o.status) for o in before] == [
        ("add", "acceptance", "FAIL"),
        ("imports", "regression", "PASS"),
    ]
    assert "add(2, 3) != 5" in before[0].result.output
    assert not all_passed(before)

    (workspace / "calc.py").write_text("def add(a, b):\n    return a + b\n")

    assert all_passed(run_verification(task, executor))


@needs_podman
def test_acceptance_check_is_hidden_from_agent_and_read_only(task, workspace):
    agent_executor = Executor(workspace=workspace, image=task.image, timeout=30)
    assert not agent_executor.run(["ls", "/acceptance"]).passed  # agent cannot see it

    task.acceptance = {"tamper": ["sh", "-c", "echo x > /acceptance/check.py"]}
    task.checks = {}
    tamper = run_verification(task, agent_executor)[0]
    assert tamper.status == "FAIL"  # read-only mount
    assert "add(2, 3)" in (task.acceptance_dir / "check.py").read_text()
