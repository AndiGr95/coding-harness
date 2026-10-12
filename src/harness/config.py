import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from harness.limits import Limits


class ConfigError(Exception):
    """The task or settings file is missing or invalid."""


@dataclass
class Task:
    name: str
    repository: str
    commit: str
    source: Path                       # local clone, never modified
    image: str                         # Podman image with the repository's dependencies
    request: str                       # what the agent is asked to do
    editable: list[str]                # files the agent may edit
    setup: list[list[str]]             # commands run once before the agent starts
    checks: dict[str, list[str]]       # regression checks, visible to the agent
    acceptance: dict[str, list[str]]   # hidden checks, run during verification only
    acceptance_dir: Path               # mounted read-only at /acceptance


PROVIDERS = {"claude": "claude-haiku-5-5", "ollama": "qwen3:8b"}  # provider -> default model


@dataclass
class Settings:
    provider: str = "claude"
    model: str = "claude-haiku-5-5"
    effort: str = "low"                 # Claude only
    max_tokens: int = 16000             # Claude only: per reply
    base_url: str = "http://localhost:11434"  # Ollama only
    model_options: dict = field(default_factory=dict)  # Ollama only
    model_timeout: int = 300
    limits: Limits = field(default_factory=Limits)
    command_timeout: int = 120
    memory: str = "1g"
    cpus: str = "2"
    pids_limit: int = 256


def _read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"cannot read {path}: {error}")


def _command(value, where: str) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(p, str) for p in value):
        raise ConfigError(f'{where} must be a list of strings, e.g. ["python", "-m", "pytest"]')
    return value


def _commands(table, where: str) -> dict[str, list[str]]:
    if not isinstance(table, dict) or not table:
        raise ConfigError(f"[{where}] must contain at least one command")
    return {name: _command(command, f"{where}.{name}") for name, command in table.items()}


def load_task(path: str | Path) -> Task:
    path = Path(path).resolve()
    data = _read_toml(path)

    required = ["name", "repository", "commit", "source", "image", "request", "editable", "checks", "acceptance"]
    missing = [key for key in required if key not in data]
    if missing:
        raise ConfigError(f"{path.name} is missing: {', '.join(missing)}")

    acceptance = data["acceptance"]
    if not isinstance(acceptance, dict) or "dir" not in acceptance or "commands" not in acceptance:
        raise ConfigError("[acceptance] needs dir and commands")

    base = path.parent  # paths in the task file are relative to it
    task = Task(
        name=data["name"],
        repository=data["repository"],
        commit=data["commit"],
        source=(base / data["source"]).resolve(),
        image=data["image"],
        request=data["request"].strip(),
        editable=list(data["editable"]),
        setup=[_command(c, f"setup[{i}]") for i, c in enumerate(data.get("setup", []))],
        checks=_commands(data["checks"], "checks"),
        acceptance=_commands(acceptance["commands"], "acceptance.commands"),
        acceptance_dir=(base / acceptance["dir"]).resolve(),
    )
    if not task.acceptance_dir.is_dir():
        raise ConfigError(f"acceptance folder not found: {task.acceptance_dir}")
    return task


def load_settings(path: str | Path | None) -> Settings:
    """Read settings; a missing file means defaults."""
    if path is None or not Path(path).exists():
        return Settings()
    data = _read_toml(Path(path))
    model = data.get("model", {})
    execution = data.get("execution", {})
    defaults = Settings()

    try:
        limits = Limits(**data.get("limits", {}))
    except TypeError as error:
        raise ConfigError(f"[limits]: {error}")

    provider = model.get("provider", defaults.provider)
    if provider not in PROVIDERS:
        raise ConfigError(f"[model] provider must be one of: {', '.join(PROVIDERS)}")

    return Settings(
        provider=provider,
        model=model.get("name", PROVIDERS[provider]),
        effort=model.get("effort", defaults.effort),
        max_tokens=model.get("max_tokens", defaults.max_tokens),
        base_url=model.get("base_url", defaults.base_url),
        model_options=model.get("options", {}),
        model_timeout=model.get("timeout", defaults.model_timeout),
        limits=limits,
        command_timeout=execution.get("timeout", defaults.command_timeout),
        memory=execution.get("memory", defaults.memory),
        cpus=execution.get("cpus", defaults.cpus),
        pids_limit=execution.get("pids_limit", defaults.pids_limit),
    )
