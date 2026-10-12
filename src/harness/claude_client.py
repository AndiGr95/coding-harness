import anthropic

from harness.model_client import ModelError


class ClaudeClient:
    """Calls the Claude API, but looks like OllamaClient to the controller.

    The controller keeps its history in Ollama's message format. This class turns
    it into Claude's format for each request and turns the reply back. Claude's
    own reply blocks (including thinking) are kept and sent back unchanged.
    """

    def __init__(
        self,
        model: str = "claude-haiku-5-5",
        effort: str = "low",
        max_tokens: int = 16000,
        timeout: int = 300,
    ):
        self.client = anthropic.Anthropic(timeout=timeout)  # reads ANTHROPIC_API_KEY
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.usage = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0}  # tokens

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        system, history = to_claude_messages(messages)
        request = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": history,
            "tools": [to_claude_tool(schema) for schema in tools or []],
            "output_config": {"effort": self.effort},
            "cache_control": {"type": "ephemeral"},  # reuse the growing history: cheaper
        }
        if not self.model.startswith("claude-haiku"):  # Haiku has no server-side fallback
            # if the model declines, the API retries the request on another model
            request["betas"] = ["server-side-fallback-2026-07-01"]
            request["fallbacks"] = "default"
        try:
            response = self.client.beta.messages.create(**request)
        except anthropic.APIError as error:
            raise ModelError(f"Claude API error: {error}") from error

        self._count(response.usage)
        if response.stop_reason == "refusal":
            raise ModelError("Claude declined the request")
        if response.stop_reason == "max_tokens":
            raise ModelError("the reply was cut off at max_tokens")
        return {"message": from_claude_response(response.content)}

    def _count(self, usage) -> None:
        self.usage["input"] += usage.input_tokens or 0
        self.usage["cache_write"] += usage.cache_creation_input_tokens or 0
        self.usage["cache_read"] += usage.cache_read_input_tokens or 0
        self.usage["output"] += usage.output_tokens or 0


def to_claude_tool(schema: dict) -> dict:
    function = schema["function"]
    return {
        "name": function["name"],
        "description": function["description"],
        "input_schema": function["parameters"],
    }


def from_claude_response(blocks) -> dict:
    text = "\n".join(block.text for block in blocks if block.type == "text")
    calls = [
        {"id": block.id, "function": {"name": block.name, "arguments": block.input}}
        for block in blocks
        if block.type == "tool_use"
    ]
    return {"role": "assistant", "content": text, "tool_calls": calls, "claude_content": blocks}


def to_claude_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    """Ollama-style history -> (system prompt, Claude messages)."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    history = []
    waiting = []  # ids of tool calls whose result has not been added yet

    def add_to_user_turn(block):
        if history and history[-1]["role"] == "user":
            history[-1]["content"].append(block)
        else:
            history.append({"role": "user", "content": [block]})

    def close_waiting():
        # Claude needs a result for every tool call before the conversation goes on
        while waiting:
            add_to_user_turn({"type": "tool_result", "tool_use_id": waiting.pop(0),
                              "content": "not executed", "is_error": True})

    for message in messages:
        role = message["role"]
        if role == "system":
            continue
        if role == "assistant":
            close_waiting()
            content = message.get("claude_content") or message.get("content") or "(no reply)"
            history.append({"role": "assistant", "content": content})
            waiting = [call["id"] for call in message.get("tool_calls") or [] if "id" in call]
        elif role == "tool" and waiting:
            result = {"type": "tool_result", "tool_use_id": waiting.pop(0), "content": message["content"]}
            if message["content"].startswith("ERROR"):
                result["is_error"] = True
            add_to_user_turn(result)
        else:
            close_waiting()
            add_to_user_turn({"type": "text", "text": message["content"]})
    return system, history
