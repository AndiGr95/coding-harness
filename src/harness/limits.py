from dataclasses import dataclass


class LimitExceeded(Exception):
    """The run must stop. `reason` is a short code such as 'action_limit'."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass
class Limits:
    max_actions: int = 30          # tool calls that are executed
    max_denied: int = 5            # tool calls rejected by validation
    max_retries: int = 3           # unusable model replies or model errors
    max_output_chars: int = 8_000  # per tool result sent back to the model


class LimitTracker:
    def __init__(self, limits: Limits | None = None):
        self.limits = limits or Limits()
        self.actions = 0
        self.denied = 0
        self.retries = 0

    def record_action(self) -> None:
        """Call before running a tool. Raises if no actions are left."""
        if self.actions >= self.limits.max_actions:
            raise LimitExceeded(
                "action_limit",
                f"action limit reached ({self.limits.max_actions} actions)",
            )
        self.actions += 1

    def record_denied(self) -> None:
        self.denied += 1
        if self.denied >= self.limits.max_denied:
            raise LimitExceeded(
                "denied_limit",
                f"too many denied actions ({self.denied})",
            )

    def record_retry(self) -> None:
        self.retries += 1
        if self.retries >= self.limits.max_retries:
            raise LimitExceeded(
                "retry_limit",
                f"too many retries ({self.retries})",
            )

    def summary(self) -> dict:
        return {
            "actions": self.actions,
            "denied": self.denied,
            "retries": self.retries,
        }


def truncate_output(text: str, max_chars: int) -> str:
    """Keep the start and end of long output and mark what was removed."""
    if len(text) <= max_chars:
        return text

    head = max_chars // 2
    tail = max_chars - head
    removed = len(text) - max_chars
    marker = f"\n[output shortened: removed {removed} of {len(text)} characters]\n"
    return text[:head] + marker + text[len(text) - tail:]
