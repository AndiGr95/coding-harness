# Coding Harness — Stage 1

## AI Usage
For this project Claude Code - Opus 5.5 was used. 

A small Python application around an LLM that fixes a bug in a repository. It takes a
bug-fix task, lets the model read and edit a **disposable copy** of the repository through
**validated tools**, runs the repository's code only inside a **Podman container**, and then
verifies the result itself with a **hidden acceptance check** and the existing regression
tests. The user gets the changed files, the diff and every check result.

The model is Claude (`claude-haiku-5-5` by default) through the Anthropic API. A local Ollama model can be
used instead (`provider = "ollama"`); see [Choice of model](#choice-of-model).

## Contents

- [Requirements](#requirements)
- [Setup](#setup)
- [Usage](#usage)
- [Architecture](#architecture)
- [The agent loop](#the-agent-loop)
- [Protecting the working environment](#protecting-the-working-environment)
- [Limits](#limits)
- [The task: OpenStock receivables bug](#the-task-openstock-receivables-bug)
- [Tests](#tests)
- [Results](#results)
- [Choice of model](#choice-of-model)
- [Known limitations](#known-limitations)

## Requirements

- Linux with [Podman](https://podman.io/) (rootless; tested with Podman 6.1)
- Python 3.12 or newer, git
- An Anthropic API key (or [Ollama](https://ollama.com) for a local model)

## Setup

```bash
python -m venv .venv
source .venv/bin/activate              # fish: source .venv/bin/activate.fish
python -m pip install -e ".[dev]"

# Target repository at the pinned commit (the harness never modifies this clone)
git clone https://github.com/TMBeaver/openstock target/openstock
git -C target/openstock checkout --detach abc87dccab96c78917b35add542284e61adc5f37

# Container image with OpenStock's dependencies (installed at build time,
# so the sandbox can run without network access)
podman build -t coding-harness-openstock -f containers/openstock.Containerfile target/openstock

# Optional: your own settings (model, effort, limits, sandbox resources)
cp config.example.toml config.toml
```

The API key is **not** stored in any file of this project. Set it in the shell:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."          # fish: set -x ANTHROPIC_API_KEY "sk-ant-..."
```

## Usage

```bash
# Checks on the starting code only, no model: the acceptance check must FAIL
python -m harness check tasks/receivables-advances/task.toml

# Let the agent fix the bug, then verify and show the diff
python -m harness run tasks/receivables-advances/task.toml

# Options
python -m harness run TASK --config config.toml --model claude-opus-5-5 --max-actions 20
```

Without a `config.toml`, the defaults from `config.example.toml` apply (Claude Haiku 5.5,
effort `low`). The CLI prints every model message and tool call as it happens, denied actions
and retries, then the changed files, the diff, the check results and the token usage.
The exit code is `0` only if the model finished **and** every final check passed.

Each run leaves a folder `runs/<task>-<timestamp>/`:

| File / folder | Content |
|---|---|
| `workspace/` | the disposable repository copy with the agent's changes |
| `baseline/` | the starting state, used for the diff |
| `report.json` | outcome, counters, token usage, every check's status, exit code and output (before and after) |
| `changes.diff` | unified diff of the agent's changes |
| `events.jsonl` | every model reply, tool call, result, denial and error |

## Architecture

```mermaid
flowchart LR
    CLI["cli.py<br/>check / run"] --> CTRL["controller.py<br/>AgentController<br/>run_task() · validate_action()"]
    CTRL <--> MODEL["claude_client.py / model_client.py<br/>ClaudeClient · OllamaClient<br/>chat()"]
    CTRL --> TOOLS["tools.py<br/>RepoTools<br/>list · read · search · edit"]
    CTRL --> EXEC["executor.py<br/>Executor<br/>run() · stop()"]
    CTRL --> LIM["limits.py<br/>LimitTracker · truncate_output()"]
    CLI --> WS["workspace.py<br/>export_commit() · snapshot() · diff_dirs()"]
    CLI --> VER["verification.py<br/>run_verification() · all_passed()"]
    VER --> EXEC
    EXEC --> PODMAN[("Podman container<br/>--network=none")]
    CLI --> CFG["config.py<br/>Task · Settings"]
```

| Module | Responsibility |
|---|---|
| `cli.py` | Interface: reads the task, prepares the workspace, runs the agent and verification, prints progress, diff and results, writes the report. |
| `controller.py` | The agent loop: sends context to the model, **validates every tool call** (known tool, argument names and types, path inside the repository, editable file, configured check) and executes only allowed ones. |
| `claude_client.py` | Claude API client with the same `chat()` interface as `OllamaClient`; converts the message history to Claude's format and back, counts tokens. |
| `model_client.py` | Ollama client and `ModelError`, the common error for "the model failed". |
| `tools.py` | Repository tools: list, read (optionally a line range), search, edit. Every path goes through one check that rejects `..`, absolute paths, symlinks out of the repository and `.git`. |
| `executor.py` | Runs a configured command in a fresh, locked-down Podman container; captures output and exit code; enforces the timeout. |
| `limits.py` | Action, denied-action, retry and output limits. |
| `workspace.py` | Disposable copy of the target commit (without `.git`), starting snapshot, diff. |
| `verification.py` | Final checks: hidden acceptance check plus regression tests; a run only counts as passed if **every** check passed. |
| `config.py` | Loads and validates `task.toml` and `config.toml`. |

The controller does not know which model it talks to: anything with a
`chat(messages, tools) -> {"message": ...}` method works. The tests use a `ScriptedModel`
with prepared replies.

### What a `run` does

```mermaid
sequenceDiagram
    participant U as User
    participant C as CLI
    participant P as Podman sandbox
    participant A as AgentController
    participant M as Claude
    U->>C: python -m harness run task.toml
    C->>C: git archive pinned commit → runs/…/workspace (no .git)
    C->>P: setup: seed_demo.py (creates the demo database)
    C->>P: checks on the starting code (acceptance: FAIL expected)
    C->>C: snapshot → runs/…/baseline
    C->>A: run_task(bug report)
    loop until finish or a limit
        A->>M: history + tool definitions
        M-->>A: tool call
        A->>A: validate (deny with error if not allowed)
        A->>P: run_check (only configured commands)
        A-->>M: tool result (shortened if too long)
    end
    C->>P: final verification: acceptance (mounted read-only) + regression tests
    C->>U: changed files, diff, check table, outcome, report folder
```

## The agent loop

```mermaid
flowchart TD
    START([task + system prompt]) --> ASK[Ask the model for the next action]
    ASK -->|ModelError: API error, refusal, cut-off reply| RETRY[retries + 1]
    ASK -->|reply without a tool call| RETRY
    ASK -->|tool calls| VAL{"validate_action()<br/>known tool? arguments and types?<br/>path inside the repo? editable file?<br/>configured check?"}
    VAL -->|no| DENY["denied + 1<br/>ERROR message back to the model"]
    VAL -->|finish| DONE([stop: finished])
    VAL -->|yes| ACT["actions + 1<br/>run the tool"]
    ACT --> RES[result back to the model<br/>shortened and marked if too long]
    RES --> ASK
    DENY --> ASK
    RETRY --> ASK
    RETRY -.->|retry limit| STOP([stop: limit reached])
    DENY -.->|denied limit| STOP
    ACT -.->|action limit| STOP
    DONE --> VERIFY[Final verification and diff]
    STOP --> VERIFY
```

The model's `finish` is only a claim. Verification always runs afterwards, also when a limit
stopped the run, and failed or unavailable checks stay visible in the output and the report.

Tools the model can call:

| Tool | Arguments | Notes |
|---|---|---|
| `list_files` | `path?` | at most 200 entries |
| `read_file` | `path`, `start_line?`, `end_line?` | stops at a whole line before the output limit and says where to continue |
| `search` | `query`, `path?` | plain text, no regular expressions (no catastrophic backtracking) |
| `edit_file` | `path`, `old`, `new` | `old` must occur exactly once; only files listed as editable in the task |
| `run_check` | `name` | a **name** from the task's `[checks]`, never a command |
| `finish` | `summary` | ends the loop |

## Protecting the working environment

```mermaid
flowchart LR
    subgraph HOST["Host"]
        SRC["target/openstock<br/>local clone, never modified"]
        RUN["runs/…/workspace<br/>disposable copy, no .git"]
        ACC["tasks/…/acceptance<br/>hidden acceptance check"]
        KEY["ANTHROPIC_API_KEY<br/>harness process only"]
    end
    subgraph BOX["Podman container (one per command)"]
        WORK["/work (read-write)"]
        ACCM["/acceptance (read-only,<br/>final verification only)"]
    end
    SRC -->|git archive| RUN
    RUN --- WORK
    ACC -.-> ACCM
```

- **Disposable copy.** Each run exports the pinned commit with `git archive` into a new folder.
  The copy has **no `.git` folder**: code running in the container can write to `/work`, and a
  planted `.git/config` (for example `core.fsmonitor`) would otherwise run commands on the host at
  the next `git diff`. The diff is computed in Python against a snapshot and never follows
  symlinks.
- **Contained execution.** Repository code and tests run only in Podman, one fresh container per
  command: `--network=none`, `--cap-drop=all`, `--security-opt=no-new-privileges`,
  `--read-only` root filesystem, memory/CPU/process limits, `--userns=keep-id`. Only the
  workspace is mounted, so the home directory, SSH keys and the API key are not visible.
  Commands are argument lists from the task file; the model can only pick a check by name.
- **Stoppable.** On a timeout or Ctrl+C the container is removed with
  `podman rm --force --time 0`, which kills every process in it; no child processes or later
  writes remain (`test_timeout_stops_container_and_children`).
- **Validated in application code.** Tool arguments and paths are checked in `controller.py` and
  `tools.py` before anything runs. Repository text and model replies are treated as untrusted
  data (the system prompt says so too).
- **Acceptance check outside the writable area.** It is mounted read-only, and only during the
  final verification; the agent's container cannot see it
  (`test_acceptance_check_is_hidden_from_agent_and_read_only`).
- **No push, merge or deployment.** The harness has no such tools, the workspace has no git
  repository, and the sandbox has no network.

## Limits

Set in `[limits]` of `config.toml`; every limit stops the run with a clear reason
(`action_limit`, `denied_limit`, `retry_limit`), after which verification still runs.

| Limit | Default | Counts |
|---|---|---|
| `max_actions` | 30 | tool calls that were executed |
| `max_denied` | 5 | tool calls rejected by validation |
| `max_retries` | 3 | model errors and replies without a usable tool call |
| `max_output_chars` | 8000 | per tool result; longer output keeps its start and end and is marked `[output shortened: …]` |
| `execution.timeout` | 120 s | per command in the sandbox |

## The task: OpenStock receivables bug

Defined in [`tasks/receivables-advances/task.toml`](tasks/receivables-advances/task.toml).

- **Repository:** [OpenStock](https://github.com/TMBeaver/openstock) (Flask + SQLite: stock,
  invoicing, advances, receivables), commit `abc87dccab96c78917b35add542284e61adc5f37`.
- **Bug:** when a bank-transfer sale is paid (fully or partly) from a customer's advance, the
  receivables report still lists it with the full gross amount, so the "Outstanding" total is too
  high. The behaviour spans three modules: `operations.Operations.sell()` creates the sale,
  `app.py` applies the advance through `db.DB.use_advance()` (a `payments` row with a **negative**
  amount, linked by `document_id`), and `db.DB.get_receivables()` ignores it.
- **May change:** only `db.py` (enforced by the controller).
- **Acceptance check:**
  [`acceptance/check_receivables.py`](tasks/receivables-advances/acceptance/check_receivables.py),
  hidden from the agent. It creates a fully paid, a partly paid and an unpaid sale, plus a paid,
  a cancelled and a cash sale, on a copy of the demo database. It **fails on the starting
  commit** (`python -m harness check …`) and must pass afterwards.
- **Regression checks** (also available to the agent through `run_check`): OpenStock's
  `tests/test_core.py`, `tests/test_reversal_advances.py`, `tests/smoke_freight.py`,
  `tests/smoke_markup.py`. The other smoke tests need a running web server and are not used.

## Tests

```bash
python -m pytest -q        # 76 tests, no API key or model needed
```

The tests use scripted model replies (`ScriptedModel`) and, for the controller, a fake executor.
The executor and verification tests start real Podman containers and are skipped if Podman is
not installed.

| Required test | Where |
|---|---|
| File tools: read, search, edit the intended files; reject a path outside the allowed area | `tests/test_tools.py`: `test_read_file`, `test_search_finds_line`, `test_edit_file_changes_content`, `test_rejects_paths_outside_repo`, `test_rejects_symlink_escape`, `test_rejects_git_dir` |
| Controller: a scripted reply calls the correct tool and receives its result | `tests/test_controller.py`: `test_scripted_reply_calls_tool_and_receives_result`, `test_run_check_uses_configured_command` |
| Invalid request: unknown tools or invalid arguments give a clear error without executing anything | `test_invalid_request_is_denied_without_action` (7 cases), `test_edit_outside_editable_files_is_denied` |
| Failed command: nonzero exit code and output stay visible; no claim that checks passed | `test_failed_check_stays_visible`, `tests/test_executor.py::test_failed_command_keeps_exit_code_and_output`, `tests/test_verification.py::test_all_passed_needs_every_check` |
| Action limit: a repeating scripted reply reaches the limit and stops | `test_action_limit_stops_repeating_model`, `tests/test_limits.py` |
| Output limit: large output is bounded and marked | `test_long_tool_output_is_shortened`, `tests/test_limits.py::test_long_output_is_bounded_and_marked`, `test_large_file_is_shortened_at_a_whole_line` |
| Bug fix: acceptance fails before and passes after the change; existing tests still pass | `tests/test_verification.py::test_acceptance_fails_on_buggy_code_and_passes_after_fix` (small repository) and the real run below |

Also covered: sandbox isolation (no network, host files invisible, timeout kills all processes),
the disposable workspace and diff, config validation, and the Claude message conversion.

## Results

Runs of `python -m harness run tasks/receivables-advances/task.toml` on 2026-10-12, with the
code in this repository. The default model is Claude Haiku 5.5 (effort `low`); the two Opus
runs (`claude-opus-5-5`, effort `high`, set in `config.toml`) are for comparison.

| Model | Run | Outcome | Actions / denied / retries | Time | Tokens (cache write / cache read / output) | Cost (approx.) |
|---|---|---|---|---|---|---|
| Haiku 5.5, `low` | 1 | SUCCESS | 9 / 0 / 0 | 24 s | 7,711 / 25,709 / 1,613 | $0.002 |
| Haiku 5.5, `low` | 2 | SUCCESS | 7 / 0 / 0 | 23 s | 4,509 / 21,389 / 1,473 | $0.002 |
| Opus 5.5, `high` | 1 | SUCCESS | 10 / 0 / 1 | 26 s | 8,271 / 21,455 / 2,101 | $0.09 |
| Opus 5.5, `high` | 2 | SUCCESS | 11 / 0 / 0 | 24 s | 6,086 / 14,905 / 1,988 | $0.08 |

Costs are estimated from the token counts and the list prices per model. In every run the
acceptance check failed on the starting code and passed afterwards, and all four regression
suites passed before and after. The retry in Opus run 1 was a text-only summary before the
model called `finish`. In Haiku run 2 the model ran only two of the four regression checks
itself; the final verification ran all of them, as always.

Diff of Haiku run 1:

```diff
--- a/db.py
+++ b/db.py
@@ -316,17 +316,22 @@
         cur = self.cursor()
         today = datetime.date.today().strftime("%Y-%m-%d")
         cur.execute(
-            "SELECT d.id, d.doc_no, d.date, d.company_id, im.name, d.gross_amount, d.due_date "
+            "SELECT d.id, d.doc_no, d.date, d.company_id, im.name, d.gross_amount, d.due_date, "
+            "IFNULL((SELECT SUM(-p.amount) FROM payments p "
+            "WHERE p.type='payment' AND p.document_id=d.id), 0) AS applied "
             "FROM documents d LEFT JOIN companies im ON d.company_id = im.code "
             "WHERE d.type='SALE' AND IFNULL(d.status,'active')='active' "
             "AND IFNULL(d.payment_method,'')='transfer' AND IFNULL(d.paid_at,'')='' "
             "ORDER BY im.name, d.date")
         out = []
         for r in cur.fetchall():
+            outstanding = round(float(r[5] or 0) - float(r[7] or 0), 2)
+            if outstanding <= 0:
+                continue
             due = (r[6] or "")[:10]
             out.append({"id": r[0], "doc_no": r[1] or "", "date": (r[2] or "")[:10],
                         "company_id": r[3] or "", "customer": r[4] or r[3] or "",
-                        "amount": float(r[5] or 0), "due_date": due,
+                        "amount": outstanding, "due_date": due,
                         "overdue": bool(due and due < today)})
         return out
```

**Manual help:** none during the runs. The bug report in `task.toml` was written by hand and
names the functions involved; the acceptance check was written and confirmed to fail on the
starting commit before the runs.

## Choice of model

The harness was first built against local Ollama models on an RTX 3070 Ti (8 GB VRAM).
On this task, `qwen2.5-coder:7b` and `qwen3:8b` (with and without thinking) did not produce a
correct fix in about 25 runs; on a deliberately easier bug they also failed. Typical failures:
calling methods that do not exist, the sign error with the negative advance payments, edits
that dropped quotes or deleted code, and loops of identical calls. The harness handled every one
of these as designed: the limits stopped the loops, and verification reported
`MODEL FINISHED, BUT CHECKS FAILED` whenever the model claimed success without a working fix.
With Claude the same harness fixed the bug in every run, with both Opus 5.5 and the much
cheaper Haiku 5.5, which is therefore the default. Ollama remains available
(`provider = "ollama"` in `config.toml`).

## Known limitations

- Podman is required for execution (tested rootless on Linux); there is deliberately no way to run
  repository code without the sandbox.
- None of OpenStock's visible regression tests calls `get_receivables()`, so during the run the
  model cannot test its fix directly; only the final verification does.
- The conversation is not shortened; with 30 actions and shortened tool output it stays well
  within the model's context.
- OpenStock writes a daily backup file under `backups/` when it runs; the snapshot for the diff is
  taken after the first checks so that this file does not show up as a change.

# Step by Step commands

cd /run/media/andi/Programs1/Projects/AAASD/openstock-demo
git checkout db.py
rm -f data/openstock.db data/openstock.db-shm data/openstock.db-wal backups/*.db
podman run --rm --userns=keep-id -v "$PWD:/work:Z" -w /work localhost/coding-harness-openstock python seed_demo.py --password demo1234
podman run --rm --userns=keep-id -v "$PWD:/work:Z" -v "$PWD/../coding-harness/tasks/receivables-advances:/task:ro,Z" -w /work localhost/coding-harness-openstock python /task/show_bug.py
podman run --rm -it --userns=keep-id -p 127.0.0.1:8080:8080 -e OPENSTOCK_HOST=0.0.0.0 -v "$PWD:/work:Z" -w /work localhost/coding-harness-openstock python app.py

cd /run/media/andi/Programs1/Projects/AAASD/coding-harness
source .venv/bin/activate.fish
set -x ANTHROPIC_API_KEY (cat ~/.config/anthropic/api_key)
python -m harness run tasks/receivables-advances/task.toml

cd /run/media/andi/Programs1/Projects/AAASD/openstock-demo
set runs ../coding-harness/runs/receivables-advances-*/
git apply $runs[-1]changes.diff
git diff --stat
podman run --rm -it --userns=keep-id -p 127.0.0.1:8080:8080 -e OPENSTOCK_HOST=0.0.0.0 -v "$PWD:/work:Z" -w /work localhost/coding-harness-openstock python app.py




