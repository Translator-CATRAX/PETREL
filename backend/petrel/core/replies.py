import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from openai import OpenAI, OpenAIError

from petrel.clients.openrouter import BenchmarkModel, ask
from petrel.core.question import Question
from petrel.core.score import Answer, RunInfo

# A formula such as \frac{1}{2} has braces too, so a brace alone does not mean JSON
JSON_START = re.compile(r"""\{\s*["'}]""")


def read_reply(text: str, finish_reason: str) -> tuple[dict[str, Any] | None, bool]:
    if finish_reason != "stop":
        return None, False
    queries = [query for item in json_objects(text) if (query := as_query(item)) is not None]
    if queries:
        return queries[-1], False
    return None, bool(text.strip()) and JSON_START.search(text) is None


def json_objects(text: str) -> Iterator[dict[str, Any]]:
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            item, end = decoder.raw_decode(text, start)
            yield item
        except json.JSONDecodeError as error:
            # Going on from the next brace would take a part of a broken query for a whole one
            end = error.pos
        start = text.find("{", end)


def as_query(item: dict[str, Any]) -> dict[str, Any] | None:
    message = item.get("message")
    if isinstance(message, dict) and isinstance(message.get("query_graph"), dict):
        return item
    return {"message": item} if isinstance(item.get("query_graph"), dict) else None


def ask_questions(
    questions: list[Question],
    model: BenchmarkModel,
    instructions: str,
    setup: str,
    repeat: int,
    max_cost: float | None,
    client: OpenAI,
) -> Iterator[Answer]:
    cost = 0.0
    for question in questions:
        if max_cost is not None and cost >= max_cost:
            raise ValueError(
                f"stopped before {question.id}: this run cost ${cost:.2f} and the limit is ${max_cost:.2f}"
            )
        asked_at = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            completion = ask(model, f"{instructions}\n\n{question.question}", client)
        except (OpenAIError, ValueError) as error:
            raise ValueError(f"{model.model}, {question.id}: {error}") from error
        cost += completion.cost
        query, refused = read_reply(completion.text, completion.finish_reason)
        yield Answer(
            id=question.id,
            refused=refused,
            query=query,
            raw=completion.text,
            run=RunInfo(
                model=model.model,
                provider=completion.provider,
                setup=setup,
                repeat=repeat,
                asked_at=asked_at,
                input_tokens=completion.input_tokens,
                output_tokens=completion.output_tokens,
                cost=completion.cost,
                finish_reason=completion.finish_reason,
            ),
        )
