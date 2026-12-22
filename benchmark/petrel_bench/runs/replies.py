import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from openai import OpenAI, OpenAIError

from petrel_bench.questions.question import Question
from petrel_bench.runs.openrouter import BenchmarkModel, ask
from petrel_bench.runs.score import Answer, RunInfo

# A key of a query in JSON, in a JSON string (\"nodes\":), without quotes or in YAML
QUERY_KEY = re.compile(
    r"""(?:^|[{,]|\\n)[ \t]*\\*["']?(?:query_graph|nodes|edges)\\*["']?[ \t]*:""", re.MULTILINE
)


def read_reply(text: str, finish_reason: str) -> tuple[dict[str, Any] | None, bool]:
    if finish_reason != "stop":
        return None, False
    queries = [query for item in json_objects(text) for query in find_queries(item)]
    if queries:
        return queries[-1], False
    return None, bool(text.strip()) and QUERY_KEY.search(text) is None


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


def find_queries(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, list):
        for item in value:
            yield from find_queries(item)
    elif isinstance(value, dict):
        if has_query_graph(value.get("message")):
            yield value
        elif has_query_graph(value):
            yield {"message": {"query_graph": value["query_graph"]}}
        else:
            yield from find_queries(list(value.values()))


def has_query_graph(value: Any) -> bool:
    # An example of a response often has an empty query graph
    graph = value.get("query_graph") if isinstance(value, dict) else None
    return isinstance(graph, dict) and bool(graph.get("nodes"))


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
                f"stopped before {question.id}: this run cost ${cost:.4f} and the limit is ${max_cost:.4f}"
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
