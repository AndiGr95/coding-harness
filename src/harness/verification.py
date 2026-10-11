from dataclasses import dataclass, replace

from harness.config import Task
from harness.executor import CommandResult, Executor


@dataclass
class CheckOutcome:
    name: str
    kind: str  # "acceptance" or "regression"
    result: CommandResult

    @property
    def status(self) -> str:
        if self.result.timed_out:
            return "TIMEOUT"
        if self.result.exit_code is None:
            return "UNAVAILABLE"
        return "PASS" if self.result.passed else "FAIL"


def run_verification(task: Task, executor: Executor) -> list[CheckOutcome]:
    """Run every acceptance and regression check. Nothing is skipped."""
    # Only the verifier sees the hidden acceptance check, and only read-only.
    verifier = replace(executor, read_only_mounts={str(task.acceptance_dir): "/acceptance"})

    outcomes = []
    for name, command in task.acceptance.items():
        outcomes.append(CheckOutcome(name, "acceptance", verifier.run(command)))
    for name, command in task.checks.items():
        outcomes.append(CheckOutcome(name, "regression", verifier.run(command)))
    return outcomes


def all_passed(outcomes: list[CheckOutcome]) -> bool:
    """True only if there were checks and every one passed."""
    return bool(outcomes) and all(outcome.status == "PASS" for outcome in outcomes)
