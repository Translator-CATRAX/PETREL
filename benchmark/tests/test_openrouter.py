import pytest

from petrel_bench.runs.openrouter import BenchmarkModel, Completion, build_request, read_completion

REPLY = {
    "id": "gen-1",
    "object": "chat.completion",
    "created": 1797737824,
    "model": "openai/gpt-6-luna",
    "provider": "OpenAI",
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "native_finish_reason": "completed",
            "message": {"role": "assistant", "content": "No query can answer this.", "refusal": None},
        }
    ],
    "usage": {
        "prompt_tokens": 38,
        "completion_tokens": 299,
        "total_tokens": 337,
        "cost": 0.0001533,
        "completion_tokens_details": {"reasoning_tokens": 172},
    },
}


def reply_with_choice(**changes):
    return REPLY | {"choices": [REPLY["choices"][0] | changes]}


def test_build_request():
    model = BenchmarkModel(group="cheap", model="qwen/qwen4-35b-a3b-20261203", provider="venice/fp8")
    assert build_request(model, "Convert this question to a TRAPI query.") == {
        "model": "qwen/qwen4-35b-a3b-20261203",
        "messages": [{"role": "user", "content": "Convert this question to a TRAPI query."}],
        "max_tokens": 16000,
        "extra_body": {
            "provider": {
                "only": ["venice/fp8"],
                "allow_fallbacks": False,
                "data_collection": "deny",
                "zdr": True,
            },
            "reasoning": {"effort": "low"},
        },
    }


def test_read_completion():
    assert read_completion(REPLY) == Completion(
        text="No query can answer this.",
        provider="OpenAI",
        input_tokens=38,
        output_tokens=299,
        cost=0.0001533,
        finish_reason="stop",
    )


def test_read_completion_when_thinking_used_every_token():
    body = reply_with_choice(finish_reason="length", message={"role": "assistant", "content": None})
    completion = read_completion(body)
    assert (completion.text, completion.finish_reason) == ("", "length")


@pytest.mark.parametrize(
    "body, reason",
    [
        pytest.param({"error": {"code": 502, "message": "Provider returned error"}}, "502", id="no_choices"),
        pytest.param(reply_with_choice(finish_reason="error"), "stopped with an error", id="error_choice"),
        pytest.param(reply_with_choice(finish_reason=None), "broken reply", id="no_finish_reason"),
    ],
)
def test_read_completion_refuses_a_failed_call(body, reason):
    with pytest.raises(ValueError, match=reason):
        read_completion(body)
