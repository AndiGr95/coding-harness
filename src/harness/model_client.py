import os

import requests


class ModelError(Exception):
    """The model could not be reached or its reply cannot be used."""


class OllamaClient:
    def __init__(
        self,
        model: str | None = None,
        base_url: str = "http://localhost:11434",
        timeout: int = 180,
        options: dict | None = None,
    ):
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.options = options or {}  # passed to Ollama unchanged, e.g. {"num_ctx": 12288}

    def chat(self, messages: list[dict], tools: list[dict] | None = None):
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        if self.options:
            payload["options"] = self.options

        try:
            response = requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as error:
            raise ModelError(f"Ollama request failed: {error}") from error
