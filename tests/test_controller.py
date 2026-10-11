import pytest

from harness.controller import AgentController
from harness.executor import CommandResult
from harness.limits import Limits
from harness.model_client import ModelError
from harness.tools import RepoTools


class ScriptedModel:
    """Returns prepared replies in order; repeats the last one when it runs out."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.received = []  # the messages sent with each call

    def chat(self, messages, tools=None):
        self.received.append([dict(m) for m in messages])
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeExecutor:
    """Stands in for Podman so controller tests run anywhere."""

    def __init__(self, exit_code=0, output="ok"):
        self.exit_code = exit_code
        self.output = output
        self.commands = []

    def run(self, argv, timeout=None):
        self.commands.append(argv)
        return CommandResult(argv, self.exit_code, self.output)


def call(tool, /, **args):
    return {"message": {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": tool, "arguments": args}}],
    }}


def text(content):
    return {"message": {"role": "assistant", "content": content}}


FINISH = call("finish", summary="done")


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (tmp_path / "README.md").write_text("hello\n")
    return tmp_path


def make_controller(repo, replies, executor=None, **kwargs):
    model = ScriptedModel(replies)
    controller = AgentController(
        model=model,
        tools=RepoTools(repo),
        executor=executor or FakeExecutor(),
        checks={"tests": ["python", "-m", "pytest"]},
        **kwargs,
    )
    return controller, model


def tool_messages(model):
    return [m for m in model.received[-1] if m["role"] == "tool"]


def test_scripted_reply_calls_tool_and_receives_result(repo):
    controller, model = make_controller(repo, [call("read_file", path="pkg/calc.py"), FINISH])

    result = controller.run_task("Fix add")

    assert result.stop_reason == "finished"
    assert result.counters["actions"] == 1
    assert "return a - b" in tool_messages(model)[0]["content"]


def test_edit_changes_file(repo):
    replies = [call("edit_file", path="pkg/calc.py", old="a - b", new="a + b"), FINISH]
    controller, _ = make_controller(repo, replies)

    controller.run_task("Fix add")

    assert "return a + b" in (repo / "pkg" / "calc.py").read_text()


def test_run_check_uses_configured_command(repo):
    executor = FakeExecutor()
    controller, _ = make_controller(repo, [call("run_check", name="tests"), FINISH], executor)

    controller.run_task("Run tests")

    assert executor.commands == [["python", "-m", "pytest"]]


@pytest.mark.parametrize("bad_call, error", [
    (call("delete_everything"), "unknown tool"),
    (call("read_file"), "missing arguments"),
    (call("read_file", path=123), "must be a string"),
    (call("read_file", path="pkg/calc.py", mode="w"), "unexpected arguments"),
    (call("read_file", path="../../etc/passwd"), "outside the repository"),
    (call("run_check", name="deploy"), "unknown check"),
    ({"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {
        "name": "read_file", "arguments": "{not json"}}]}}, "not valid JSON"),
])
def test_invalid_request_is_denied_without_action(repo, bad_call, error):
    executor = FakeExecutor()
    controller, model = make_controller(repo, [bad_call, FINISH], executor)

    result = controller.run_task("Do something")

    assert result.counters == {"actions": 0, "denied": 1, "retries": 0}
    assert executor.commands == []
    assert error in tool_messages(model)[0]["content"]


def test_edit_outside_editable_files_is_denied(repo):
    replies = [call("edit_file", path="README.md", old="hello", new="bye"), FINISH]
    controller, _ = make_controller(repo, replies, editable=["pkg/calc.py"])

    result = controller.run_task("Fix add")

    assert result.counters["denied"] == 1
    assert (repo / "README.md").read_text() == "hello\n"


def test_failed_check_stays_visible(repo):
    executor = FakeExecutor(exit_code=1, output="1 failed, 2 passed")
    controller, model = make_controller(repo, [call("run_check", name="tests"), FINISH], executor)

    result = controller.run_task("Fix add")

    assert result.check_results[0].exit_code == 1
    assert not result.check_results[0].passed
    content = tool_messages(model)[0]["content"]
    assert "exit code: 1" in content
    assert "1 failed" in content


def test_action_limit_stops_repeating_model(repo):
    controller, model = make_controller(
        repo, [call("read_file", path="pkg/calc.py")], limits=Limits(max_actions=3)
    )

    result = controller.run_task("Loop forever")

    assert result.stop_reason == "action_limit"
    assert result.counters["actions"] == 3
    assert len(tool_messages(model)) == 3  # the 4th request was not executed


def test_denied_limit_stops_run(repo):
    controller, _ = make_controller(repo, [call("rm_rf")], limits=Limits(max_denied=3))

    result = controller.run_task("Break things")

    assert result.stop_reason == "denied_limit"
    assert result.counters["denied"] == 3


def test_text_replies_count_as_retries(repo):
    controller, _ = make_controller(repo, [text("I think the bug is in add.")], limits=Limits(max_retries=2))

    result = controller.run_task("Fix add")

    assert result.stop_reason == "retry_limit"


def test_model_error_counts_as_retry(repo):
    error = ModelError("the model server is not reachable")
    controller, _ = make_controller(repo, [error], limits=Limits(max_retries=2))

    result = controller.run_task("Fix add")

    assert result.stop_reason == "retry_limit"
    assert any(e["kind"] == "model_error" for e in result.events)


def test_tool_call_written_as_text_is_understood(repo):
    reply = text('{"name": "read_file", "arguments": {"path": "pkg/calc.py"}}')
    controller, model = make_controller(repo, [reply, FINISH])

    result = controller.run_task("Fix add")

    assert result.counters["actions"] == 1
    assert "return a - b" in tool_messages(model)[0]["content"]


def test_long_tool_output_is_shortened(repo):
    (repo / "big.txt").write_text("x" * 5000)
    replies = [call("read_file", path="big.txt"), FINISH]
    controller, model = make_controller(repo, replies, limits=Limits(max_output_chars=100))

    controller.run_task("Read big file")

    assert "[output shortened" in tool_messages(model)[0]["content"]


def test_read_file_with_line_range(repo):
    replies = [call("read_file", path="pkg/calc.py", start_line=2, end_line=2), FINISH]
    controller, model = make_controller(repo, replies)

    controller.run_task("Fix add")

    assert tool_messages(model)[0]["content"].startswith("    return a - b")


def test_line_numbers_sent_as_text_are_accepted(repo):
    replies = [call("read_file", path="pkg/calc.py", start_line="2"), FINISH]
    controller, _ = make_controller(repo, replies)

    result = controller.run_task("Fix add")

    assert result.counters["actions"] == 1


def test_only_first_of_several_text_tool_calls_is_used(repo):
    reply = text(
        '```json\n{"name": "read_file", "arguments": {"path": "pkg/calc.py"}}\n```\n'
        '```json\n{"name": "finish", "arguments": {"summary": "done"}}\n```'
    )
    controller, _ = make_controller(repo, [reply, FINISH])

    result = controller.run_task("Fix add")

    assert result.counters["actions"] == 1
