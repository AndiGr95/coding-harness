from pathlib import Path

from harness.cli import main

TASK = Path(__file__).resolve().parent.parent / "tasks" / "receivables-advances" / "task.toml"


def test_run_without_api_key_stops_with_clear_error(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # no config.toml here: defaults, provider = claude

    exit_code = main(["run", str(TASK)])

    assert exit_code == 2
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()  # stopped before any work was done


def test_unknown_task_file_is_a_config_error(tmp_path, capsys):
    exit_code = main(["check", str(tmp_path / "missing.toml")])

    assert exit_code == 2
    assert "Configuration error" in capsys.readouterr().err
