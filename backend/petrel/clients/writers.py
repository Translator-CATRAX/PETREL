import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

CODEX_HOME_VARIABLE = "PETREL_CODEX_HOME"
WRITER_TIMEOUT_SECONDS = 300
ANSWER_ITEMS = ("agent_message", "reasoning")
# A read-only sandbox still lets Codex search the web and use its ChatGPT connectors
CODEX_WITHOUT_TOOLS = (
    "-c",
    'web_search="disabled"',
    "-c",
    "features.apps=false",
    "-c",
    "features.shell_tool=false",
    "-c",
    "features.unified_exec=false",
    "-c",
    "features.memories=false",
)
# The writers use their own logins, not the keys or the Claude Code session of the shell that starts PETREL
DROPPED_VARIABLE_PREFIXES = ("CLAUDE", "ANTHROPIC_")
DROPPED_VARIABLES = {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"}


def writer_environment(environment: Mapping[str, str]) -> dict[str, str]:
    return {
        name: value
        for name, value in environment.items()
        if not name.startswith(DROPPED_VARIABLE_PREFIXES) and name not in DROPPED_VARIABLES
    }


def codex_home() -> Path:
    value = os.environ.get(CODEX_HOME_VARIABLE)
    if not value:
        raise ValueError(f"{CODEX_HOME_VARIABLE} is not set")
    # Codex runs in a temporary folder, where a relative path would point somewhere else
    home = Path(value).expanduser().resolve()
    if not home.is_dir():
        raise ValueError(f"{CODEX_HOME_VARIABLE} is not a folder: {home}")
    return home


def read_claude_reply(stdout: str, stderr: str) -> dict[str, Any]:
    try:
        reply = json.loads(stdout)
    except json.JSONDecodeError:
        raise ValueError(stderr.strip() or "claude printed no reply") from None
    if reply.get("is_error"):
        raise ValueError(reply.get("result"))
    answer = reply.get("structured_output")
    if not isinstance(answer, dict):
        raise ValueError(f"no structured output: {reply.get('result')}")
    return answer


def check_codex_events(stdout: str, stderr: str) -> None:
    try:
        events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        failures = [event["error"]["message"] for event in events if event["type"] == "turn.failed"]
        items = [event["item"] for event in events if event["type"].startswith("item.")]
        errors = [
            item["message"] for item in items if item["type"] == "error" and item.get("severity") != "warning"
        ]
        extra = sorted({item["type"] for item in items}.difference(ANSWER_ITEMS, ["error"]))
    except (ValueError, KeyError, TypeError) as error:
        last_line = (stderr.strip().splitlines() or ["nothing"])[-1]
        raise ValueError(
            f"codex printed a bad event line ({error!r}), stderr ends with: {last_line}"
        ) from None
    if failures:
        raise ValueError(failures[-1])
    if errors:
        raise ValueError(errors[-1])
    if extra:
        raise ValueError(f"codex did more than answer: {', '.join(extra)}")


def ask_claude(model: str, prompt: str, schema: dict[str, Any], folder: Path) -> dict[str, Any]:
    done = subprocess.run(
        ["claude", "-p", prompt, "--model", model, "--safe-mode", "--tools", "", "--strict-mcp-config"]
        + ["--no-session-persistence", "--output-format", "json", "--json-schema", json.dumps(schema)],
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=WRITER_TIMEOUT_SECONDS,
        env=writer_environment(os.environ),
    )
    return read_claude_reply(done.stdout, done.stderr)


def codex_command(model: str, prompt: str, schema_file: Path, answer_file: Path) -> list[str]:
    return (
        ["codex", "exec", prompt, "-m", model, "--ephemeral", "--ignore-user-config", "--ignore-rules"]
        + ["--skip-git-repo-check", "-s", "read-only", *CODEX_WITHOUT_TOOLS]
        + ["--output-schema", str(schema_file), "--json", "-o", str(answer_file)]
    )


def ask_codex(model: str, prompt: str, schema: dict[str, Any], folder: Path) -> dict[str, Any]:
    # The schema and the answer stay outside the folder that Codex works in
    schema_file = folder.parent / "schema.json"
    schema_file.write_text(json.dumps(schema))
    answer_file = folder.parent / "answer.json"
    done = subprocess.run(
        codex_command(model, prompt, schema_file, answer_file),
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=WRITER_TIMEOUT_SECONDS,
        env=writer_environment(os.environ) | {"CODEX_HOME": str(codex_home())},
    )
    check_codex_events(done.stdout, done.stderr)
    if done.returncode != 0:
        raise ValueError((done.stderr.strip().splitlines() or [f"codex exited with {done.returncode}"])[-1])
    answer: dict[str, Any] = json.loads(answer_file.read_text())
    return answer


def ask_writer(model: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
    with TemporaryDirectory() as temporary:
        folder = Path(temporary) / "empty"
        folder.mkdir()
        ask = ask_claude if model.startswith("claude-") else ask_codex
        try:
            return ask(model, prompt, schema, folder)
        except subprocess.TimeoutExpired:
            raise ValueError(f"no answer after {WRITER_TIMEOUT_SECONDS} seconds") from None
