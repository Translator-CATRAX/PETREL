import json
from pathlib import Path

import pytest

from petrel_bench.sets.writers import check_codex_events, codex_command, read_claude_reply, writer_environment

ANSWER = {
    "question": "My shingles rash cleared up months ago, but the same spot still burns. What helps?",
    "why_hard": "The reader has to see that the burning pain is postherpetic neuralgia.",
    "skip": "",
}
CLAUDE_REPLY = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "num_turns": 2,
    "result": json.dumps(ANSWER),
    "structured_output": ANSWER,
    "stop_reason": "tool_use",
    "permission_denials": [],
}
CLAUDE_ERROR = {
    "type": "result",
    "subtype": "success",
    "is_error": True,
    "api_error_status": 404,
    "result": "There's an issue with the selected model (claude-nope). It may not exist or you may not "
    "have access to it. Run --model to pick a different model.",
}
CODEX_ANSWER = [
    {"type": "thread.started", "thread_id": "01a29196-95fa-7532-b47c-01e31d436358"},
    {"type": "turn.started"},
    {
        "type": "item.completed",
        "item": {
            "id": "item_0",
            "type": "agent_message",
            "text": json.dumps(ANSWER),
            "phase": "final_answer",
        },
    },
    {"type": "turn.completed", "usage": {"input_tokens": 15093, "output_tokens": 72}},
]
CODEX_TOOL = [
    {"type": "thread.started", "thread_id": "01a29198-4342-7a60-acf5-fa2e829661ca"},
    {"type": "turn.started"},
    {
        "type": "item.completed",
        "item": {"id": "item_0", "type": "agent_message", "text": "I’ll run `ls`.", "phase": "commentary"},
    },
    {"type": "item.started", "item": {"id": "item_1", "type": "tool_call", "tool": "exec"}},
    {
        "type": "item.started",
        "item": {
            "id": "item_2",
            "type": "command_execution",
            "command": "/bin/zsh -lc ls",
            "status": "in_progress",
        },
    },
    {
        "type": "item.completed",
        "item": {
            "id": "item_2",
            "type": "command_execution",
            "command": "/bin/zsh -lc ls",
            "status": "completed",
        },
    },
    {"type": "item.completed", "item": {"id": "item_1", "type": "tool_call", "tool": "exec"}},
    {
        "type": "item.completed",
        "item": {"id": "item_3", "type": "agent_message", "text": "done.", "phase": "final_answer"},
    },
    {"type": "turn.completed", "usage": {"input_tokens": 28058, "output_tokens": 43}},
]
CODEX_WARNING = {
    "type": "item.completed",
    "item": {
        "id": "item_0",
        "type": "error",
        "message": "Model metadata for `gpt-nope` not found. Defaulting to fallback metadata.",
        "severity": "warning",
    },
}
CODEX_ERROR = {
    "type": "item.completed",
    "item": {"id": "item_0", "type": "error", "message": "stream disconnected before completion"},
}
CODEX_FAILED = [
    {"type": "thread.started", "thread_id": "01a29196-aa12-7fb3-8fcb-7606e384f056"},
    CODEX_WARNING,
    {"type": "turn.started"},
    {
        "type": "error",
        "message": "The 'gpt-nope' model is not supported when using Codex with a ChatGPT account.",
    },
    {
        "type": "turn.failed",
        "error": {
            "message": "The 'gpt-nope' model is not supported when using Codex with a ChatGPT account."
        },
    },
]


def json_lines(events):
    return "".join(json.dumps(event) + "\n" for event in events)


def test_read_claude_reply():
    assert read_claude_reply(json.dumps(CLAUDE_REPLY), "") == ANSWER


@pytest.mark.parametrize(
    "stdout, stderr, message",
    [
        (json.dumps(CLAUDE_ERROR), "[claude-code:unrecognized_model]", CLAUDE_ERROR["result"]),
        (
            json.dumps(CLAUDE_REPLY | {"structured_output": None, "result": "I cannot write that."}),
            "",
            "no structured output: I cannot write that.",
        ),
        ("", "error: unknown option '--safe-mode'\n", "error: unknown option '--safe-mode'"),
    ],
)
def test_read_claude_reply_failed(stdout, stderr, message):
    with pytest.raises(ValueError) as error:
        read_claude_reply(stdout, stderr)
    assert str(error.value) == message


@pytest.mark.parametrize(
    "stdout",
    [json_lines(CODEX_ANSWER), json_lines([CODEX_WARNING, *CODEX_ANSWER]), json_lines(CODEX_ANSWER) + "\n"],
)
def test_check_codex_events(stdout):
    check_codex_events(stdout, "")


@pytest.mark.parametrize(
    "stdout, stderr, message",
    [
        (json_lines(CODEX_TOOL), "", "codex did more than answer: command_execution, tool_call"),
        (
            json_lines(CODEX_FAILED),
            "",
            "The 'gpt-nope' model is not supported when using Codex with a ChatGPT account.",
        ),
        (json_lines([CODEX_ERROR, *CODEX_ANSWER]), "", "stream disconnected before completion"),
        (
            json_lines(CODEX_ANSWER[:2])
            + '{"type": "item.completed", "item": {"id": "item_0", "type": "agent_mess\n',
            "WARN stream error, retrying 1/5\nError: stream disconnected before completion\n",
            "codex printed a bad event line (JSONDecodeError('Unterminated string starting at: "
            "line 1 column 61 (char 60)')), stderr ends with: Error: stream disconnected before completion",
        ),
        (
            json_lines([{"thread_id": "01a29196-95fa-7532-b47c-01e31d436358"}, *CODEX_ANSWER[1:]]),
            "",
            "codex printed a bad event line (KeyError('type')), stderr ends with: nothing",
        ),
    ],
)
def test_check_codex_events_failed(stdout, stderr, message):
    with pytest.raises(ValueError) as error:
        check_codex_events(stdout, stderr)
    assert str(error.value) == message


def test_codex_command_turns_off_every_tool_it_can():
    command = codex_command(
        "gpt-6.2-sol", "Write one question.", Path("/t/schema.json"), Path("/t/answer.json")
    )
    assert command == [
        "codex",
        "exec",
        "Write one question.",
        "-m",
        "gpt-6.2-sol",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "-s",
        "read-only",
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
        "--output-schema",
        "/t/schema.json",
        "--json",
        "-o",
        "/t/answer.json",
    ]


def test_writer_environment_drops_the_session_and_other_accounts():
    environment = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/Users/writer",
        "LANG": "en_US.UTF-8",
        "CLAUDECODE": "1",
        "CLAUDE_EFFORT": "high",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "ANTHROPIC_API_KEY": "sk-ant-test",
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
        "OPENAI_API_KEY": "sk-test",
        "CODEX_API_KEY": "sk-test",
        "OPENAI_BASE_URL": "http://127.0.0.1:9",
    }
    assert writer_environment(environment) == {
        "PATH": "/usr/bin:/bin",
        "HOME": "/Users/writer",
        "LANG": "en_US.UTF-8",
    }
