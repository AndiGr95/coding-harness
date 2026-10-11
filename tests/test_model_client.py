
from unittest.mock import Mock, patch

import pytest
import requests

from harness.model_client import ModelError, OllamaClient


def test_chat_sends_request_to_ollama():
    client = OllamaClient(model="qwen2.5-coder:7b")

    expected = {
        "message": {
            "role": "assistant",
            "content": "Hello",
        }
    }

    with patch("harness.model_client.requests.post") as post:
        post.return_value = Mock()
        post.return_value.json.return_value = expected
        post.return_value.raise_for_status.return_value = None

        result = client.chat([
            {"role": "user", "content": "Say hello"}
        ])

    assert result == expected
    post.assert_called_once()
    assert post.call_args.kwargs["json"]["model"] == "qwen2.5-coder:7b"


def test_connection_error_becomes_model_error():
    client = OllamaClient(model="qwen2.5-coder:7b")

    with patch("harness.model_client.requests.post", side_effect=requests.ConnectionError("refused")):
        with pytest.raises(ModelError, match="refused"):
            client.chat([{"role": "user", "content": "Say hello"}])
