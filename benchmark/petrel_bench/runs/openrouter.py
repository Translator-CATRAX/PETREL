import json
from pathlib import Path
from typing import Any, Literal

from openai import APIStatusError, OpenAI
from pydantic import TypeAdapter, ValidationError
from ruamel.yaml import YAML

from petrel_bench.questions.question import Model

OPENROUTER_URL = "https://openrouter.ai/api/v1"
MAX_OUTPUT_TOKENS = 16_000


class BenchmarkModel(Model):
    group: Literal["frontier", "cheap"]
    model: str
    provider: str


class Completion(Model):
    text: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost: float
    finish_reason: str


def load_models(path: Path) -> dict[str, BenchmarkModel]:
    return TypeAdapter(dict[str, BenchmarkModel]).validate_python(YAML(typ="safe").load(path))


def build_request(model: BenchmarkModel, message: str) -> dict[str, Any]:
    return {
        "model": model.model,
        "messages": [{"role": "user", "content": message}],
        "max_tokens": MAX_OUTPUT_TOKENS,
        "extra_body": {
            "provider": {
                "only": [model.provider],
                "allow_fallbacks": False,
                "data_collection": "deny",
                "zdr": True,
            },
            "reasoning": {"effort": "low"},
        },
    }


def ask(model: BenchmarkModel, message: str, client: OpenAI) -> Completion:
    try:
        # The SDK's own reply type does not have OpenRouter's provider and cost
        response = client.chat.completions.with_raw_response.create(**build_request(model, message))
    except APIStatusError as error:
        # The error's own text leaves out what the provider said
        raise ValueError(f"OpenRouter sent HTTP {error.status_code}: {error.body}") from error
    return read_completion(json.loads(response.text))


def read_completion(body: dict[str, Any]) -> Completion:
    try:
        choice = body["choices"][0]
        completion = Completion(
            text=choice["message"]["content"] or "",
            provider=body["provider"],
            input_tokens=body["usage"]["prompt_tokens"],
            output_tokens=body["usage"]["completion_tokens"],
            cost=body["usage"]["cost"],
            finish_reason=choice["finish_reason"],
        )
    except (KeyError, IndexError, TypeError, ValidationError) as error:
        raise ValueError(f"OpenRouter sent a broken reply: {body}") from error
    if completion.finish_reason == "error":
        raise ValueError(f"the model stopped with an error: {body}")
    return completion
