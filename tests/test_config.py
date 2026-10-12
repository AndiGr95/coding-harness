from pathlib import Path

import pytest

from harness.config import ConfigError, load_settings, load_task

ROOT = Path(__file__).resolve().parent.parent
TASK = ROOT / "tasks" / "receivables-advances" / "task.toml"


def test_load_real_task():
    task = load_task(TASK)

    assert task.name == "receivables-advances"
    assert task.editable == ["db.py"]
    assert task.checks["core"] == ["python", "tests/test_core.py"]
    assert task.acceptance_dir == TASK.parent / "acceptance"
    assert task.source == ROOT / "target" / "openstock"


def write_task(tmp_path, checks='core = ["python", "t.py"]'):
    (tmp_path / "acceptance").mkdir(exist_ok=True)
    path = tmp_path / "task.toml"
    path.write_text(f"""
name = "t"
repository = "https://example.com/repo"
commit = "abc"
source = "repo"
image = "img"
request = "fix it"
editable = ["a.py"]

[checks]
{checks}

[acceptance]
dir = "acceptance"
commands.accept = ["python", "/acceptance/check.py"]
""")
    return path


def test_command_must_be_a_list(tmp_path):
    with pytest.raises(ConfigError, match="list of strings"):
        load_task(write_task(tmp_path, checks='core = "python t.py"'))


def test_missing_key(tmp_path):
    path = write_task(tmp_path)
    path.write_text(path.read_text().replace('image = "img"\n', ""))
    with pytest.raises(ConfigError, match="missing: image"):
        load_task(path)


def test_settings_defaults_when_file_missing(tmp_path):
    settings = load_settings(tmp_path / "nope.toml")
    assert settings.provider == "claude"
    assert settings.model == "claude-haiku-5-5"
    assert settings.limits.max_actions == 30


def test_settings_from_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[model]\nprovider = "ollama"\n[model.options]\nnum_ctx = 8192\n[limits]\nmax_actions = 5\n')

    settings = load_settings(path)

    assert settings.provider == "ollama"
    assert settings.model == "qwen3:8b"  # the default model for that provider
    assert settings.model_options == {"num_ctx": 8192}
    assert settings.limits.max_actions == 5


def test_unknown_limit_is_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[limits]\nmax_coffee = 3\n")
    with pytest.raises(ConfigError, match="max_coffee"):
        load_settings(path)


def test_unknown_provider_is_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[model]\nprovider = "skynet"\n')
    with pytest.raises(ConfigError, match="provider must be one of"):
        load_settings(path)


def test_example_config_is_valid():
    settings = load_settings(ROOT / "config.example.toml")
    assert settings.provider == "claude"
