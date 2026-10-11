import argparse
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from harness.claude_client import ClaudeClient
from harness.config import ConfigError, Settings, Task, load_settings, load_task
from harness.controller import AgentController
from harness.executor import Executor
from harness.model_client import OllamaClient
from harness.tools import RepoTools
from harness.verification import CheckOutcome, all_passed, run_verification
from harness.workspace import WorkspaceError, diff_dirs, export_commit, snapshot


def short(text, limit: int = 300) -> str:
    text = str(text).strip()
    return text if len(text) <= limit else text[:limit] + " …"


def print_event(kind: str, data: dict) -> None:
    """Live progress from the controller."""
    if kind == "model" and data["content"].strip():
        print(f"  model: {short(data['content'])}")
    elif kind == "action":
        args = ", ".join(f"{k}={short(repr(v), 60)}" for k, v in data["args"].items())
        print(f"→ {data['tool']}({args})")
    elif kind == "result":
        lines = data["output"].splitlines() or [""]
        for line in lines[:3]:
            print(f"    {short(line, 120)}")
        if len(lines) > 3:
            print(f"    … ({len(lines)} lines)")
    elif kind == "denied":
        print(f"✗ DENIED: {data['error']}")
    elif kind == "model_error":
        print(f"✗ MODEL ERROR: {data['error']}")
    elif kind == "stopped":
        print(f"■ STOPPED: {data['message']}")
    elif kind == "finished":
        print(f"✓ model finished: {short(data['summary'])}")


def print_checks(title: str, outcomes: list[CheckOutcome]) -> None:
    print(f"\n{title}")
    for outcome in outcomes:
        print(f"  {outcome.status:<12} {outcome.kind:<11} {outcome.name:<20} exit={outcome.result.exit_code}")
        if outcome.status != "PASS":
            lines = outcome.result.output.strip().splitlines()
            failing = [line for line in lines if "FAIL" in line or "Error" in line]
            for line in (failing or lines)[-8:]:
                print(f"      | {line}")


def check_report(outcomes: list[CheckOutcome]) -> list[dict]:
    return [
        {
            "name": o.name,
            "kind": o.kind,
            "status": o.status,
            "exit_code": o.result.exit_code,
            "duration": round(o.result.duration, 2),
            "output": o.result.output,
        }
        for o in outcomes
    ]


def make_model(settings: Settings):
    if settings.provider == "claude":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ConfigError('ANTHROPIC_API_KEY is not set (fish: set -x ANTHROPIC_API_KEY "sk-ant-...")')
        return ClaudeClient(
            model=settings.model,
            effort=settings.effort,
            max_tokens=settings.max_tokens,
            timeout=settings.model_timeout,
        )
    return OllamaClient(
        model=settings.model,
        base_url=settings.base_url,
        timeout=settings.model_timeout,
        options=settings.model_options,
    )


def prepare(task: Task, settings: Settings, run_dir: Path) -> tuple[Path, Executor]:
    """Create the disposable workspace and run the setup commands."""
    workspace = run_dir / "workspace"
    print(f"Exporting {task.repository} @ {task.commit[:10]} → {workspace}")
    export_commit(task.source, task.commit, workspace)

    executor = Executor(
        workspace=workspace,
        image=task.image,
        timeout=settings.command_timeout,
        memory=settings.memory,
        cpus=settings.cpus,
        pids_limit=settings.pids_limit,
    )
    for command in task.setup:
        print(f"Setup: {' '.join(command)}")
        result = executor.run(command)
        if not result.passed:
            raise WorkspaceError(f"setup failed (exit {result.exit_code}):\n{result.output}")
    return workspace, executor


def command_check(task: Task, settings: Settings, run_dir: Path) -> int:
    """Run the checks on the starting code, without the agent."""
    _, executor = prepare(task, settings, run_dir)
    outcomes = run_verification(task, executor)
    print_checks("Checks on the starting code:", outcomes)
    (run_dir / "report.json").write_text(json.dumps({"before": check_report(outcomes)}, indent=2))
    return 0 if all_passed(outcomes) else 1


def command_run(task: Task, settings: Settings, model, run_dir: Path) -> int:
    workspace, executor = prepare(task, settings, run_dir)

    before = run_verification(task, executor)
    print_checks("Checks on the starting code:", before)
    # Snapshot after the first checks, so files they create are not part of the diff.
    snapshot(workspace, run_dir / "baseline")

    print(f"\nAgent: {settings.provider} / {settings.model}, limits: {asdict(settings.limits)}\n")
    controller = AgentController(
        model=model,
        tools=RepoTools(workspace, max_read_chars=settings.limits.max_output_chars - 500),
        executor=executor,
        checks=task.checks,
        limits=settings.limits,
        editable=task.editable,
        on_event=print_event,
    )
    result = controller.run_task(task.request)

    after = run_verification(task, executor)
    changed, diff = diff_dirs(run_dir / "baseline", workspace)
    success = result.stop_reason == "finished" and all_passed(after)

    print("\nChanged files:")
    for name in changed or ["(none)"]:
        print(f"  {name}")
    print("\nDiff:")
    print(diff or "  (no changes)")
    print_checks("Checks on the resulting code:", after)

    if result.stop_reason == "finished":
        outcome = "SUCCESS" if success else "MODEL FINISHED, BUT CHECKS FAILED"
    else:
        checks = "checks passed" if all_passed(after) else "CHECKS FAILED"
        outcome = f"STOPPED ({result.stop_reason}), {checks}"
    usage = getattr(model, "usage", None)  # token counts, if the client tracks them
    print(f"\nActions: {result.counters}")
    if usage:
        print(f"Tokens:  {usage}")
    print(f"Outcome: {outcome}")
    print(f"Report:  {run_dir}")

    (run_dir / "changes.diff").write_text(diff)
    (run_dir / "events.jsonl").write_text(
        "".join(json.dumps(event, default=str) + "\n" for event in result.events)
    )
    (run_dir / "report.json").write_text(json.dumps({
        "task": task.name,
        "repository": task.repository,
        "commit": task.commit,
        "provider": settings.provider,
        "model": settings.model,
        "outcome": outcome,
        "success": success,
        "stop_reason": result.stop_reason,
        "model_summary": result.summary,
        "counters": result.counters,
        "tokens": usage,
        "changed_files": changed,
        "before": check_report(before),
        "after": check_report(after),
    }, indent=2))
    return 0 if success else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness", description="A small coding harness.")
    parser.add_argument("command", choices=["check", "run"],
                        help="check: run the checks on the starting code; run: let the agent fix the task")
    parser.add_argument("task", help="path to a task.toml")
    parser.add_argument("--config", default="config.toml", help="settings file (default: config.toml)")
    parser.add_argument("--model", help="model name, overrides the config")
    parser.add_argument("--max-actions", type=int, help="overrides limits.max_actions")
    args = parser.parse_args(argv)

    try:
        task = load_task(args.task)
        settings = load_settings(args.config)
        if args.model:
            settings.model = args.model
        if args.max_actions:
            settings.limits.max_actions = args.max_actions
        model = make_model(settings) if args.command == "run" else None
    except ConfigError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    run_dir = Path("runs") / f"{task.name}-{datetime.now():%Y%m%d-%H%M%S}"
    run_dir.mkdir(parents=True)
    try:
        if args.command == "check":
            return command_check(task, settings, run_dir)
        return command_run(task, settings, model, run_dir)
    except WorkspaceError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted. Running containers were stopped.", file=sys.stderr)
        return 130
