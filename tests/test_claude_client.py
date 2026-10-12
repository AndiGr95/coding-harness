from types import SimpleNamespace

import pytest

from harness.claude_client import ClaudeClient, to_claude_messages
from harness.model_client import ModelError


def text_block(text):
    return SimpleNamespace(type="text", text=text)


def tool_block(id, name, input):
    return SimpleNamespace(type="tool_use", id=id, name=name, input=input)


class FakeMessages:
    """Stands in for client.beta.messages: records the request, returns a prepared reply."""

    def __init__(self, blocks, stop_reason="tool_use"):
        usage = SimpleNamespace(input_tokens=100, cache_creation_input_tokens=0,
                                cache_read_input_tokens=900, output_tokens=50)
        self.reply = SimpleNamespace(content=blocks, stop_reason=stop_reason, usage=usage)
        self.requests = []

    def create(self, **request):
        self.requests.append(request)
        return self.reply


def make_client(monkeypatch, blocks, stop_reason="tool_use", model="claude-opus-5-5"):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    client = ClaudeClient(model=model)
    fake = FakeMessages(blocks, stop_reason)
    client.client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
    return client, fake


TOOLS = [{"type": "function", "function": {
    "name": "read_file", "description": "Read a file.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
}}]


def test_reply_is_converted_to_ollama_format(monkeypatch):
    blocks = [text_block("Let me look."), tool_block("tu_1", "read_file", {"path": "db.py"})]
    client, fake = make_client(monkeypatch, blocks)

    reply = client.chat([{"role": "system", "content": "You fix bugs."},
                         {"role": "user", "content": "Fix it"}], tools=TOOLS)

    message = reply["message"]
    assert message["content"] == "Let me look."
    assert message["tool_calls"] == [
        {"id": "tu_1", "function": {"name": "read_file", "arguments": {"path": "db.py"}}}
    ]
    request = fake.requests[0]
    assert request["system"] == "You fix bugs."
    assert request["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Fix it"}]}]
    assert request["tools"][0]["input_schema"]["required"] == ["path"]
    assert client.usage == {"input": 100, "cache_write": 0, "cache_read": 900, "output": 50}


def test_tool_results_are_linked_to_their_calls():
    blocks = [tool_block("tu_1", "read_file", {"path": "a.py"}),
              tool_block("tu_2", "read_file", {"path": "../x"})]
    history = [
        {"role": "system", "content": "You fix bugs."},
        {"role": "user", "content": "Fix it"},
        {"role": "assistant", "content": "", "claude_content": blocks,
         "tool_calls": [{"id": "tu_1"}, {"id": "tu_2"}]},
        {"role": "tool", "tool_name": "read_file", "content": "print('a')"},
        {"role": "tool", "content": "ERROR: path is outside the repository: ../x"},
    ]

    system, messages = to_claude_messages(history)

    assert system == "You fix bugs."
    assert messages[1] == {"role": "assistant", "content": blocks}  # sent back unchanged
    assert messages[2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "tu_1", "content": "print('a')"},
        {"type": "tool_result", "tool_use_id": "tu_2", "is_error": True,
         "content": "ERROR: path is outside the repository: ../x"},
    ]}


def test_unanswered_tool_call_gets_a_result_before_the_next_turn():
    history = [
        {"role": "user", "content": "Fix it"},
        {"role": "assistant", "content": "", "claude_content": [], "tool_calls": [{"id": "tu_1"}]},
        {"role": "user", "content": "Reply with a tool call."},
    ]

    _, messages = to_claude_messages(history)

    assert messages[2]["content"][0]["tool_use_id"] == "tu_1"
    assert messages[2]["content"][1] == {"type": "text", "text": "Reply with a tool call."}


def test_refusal_becomes_model_error(monkeypatch):
    client, _ = make_client(monkeypatch, [], stop_reason="refusal")
    with pytest.raises(ModelError, match="declined"):
        client.chat([{"role": "user", "content": "Fix it"}])


def test_fallback_only_for_models_that_support_it(monkeypatch):
    message = [{"role": "user", "content": "Fix it"}]
    opus, opus_api = make_client(monkeypatch, [text_block("ok")], model="claude-opus-5-5")
    haiku, haiku_api = make_client(monkeypatch, [text_block("ok")], model="claude-haiku-5-5")

    opus.chat(message)
    haiku.chat(message)

    assert opus_api.requests[0]["fallbacks"] == "default"
    assert "fallbacks" not in haiku_api.requests[0]
