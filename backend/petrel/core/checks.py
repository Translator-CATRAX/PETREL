import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from petrel.clients.nodenorm import get_normalized_nodes
from petrel.clients.retriever import get_meta_kg, is_retryable, post_query, read_json_object
from petrel.clients.validator import trapi_errors
from petrel.core.question import Gold, Question
from petrel.core.score import Answer, NormalizedId, Retrieved
from petrel.core.trapi import (
    SYMMETRIC_PREDICATES,
    answer_node,
    as_lookup,
    gold_to_queries,
    gold_to_query,
    pinned_curies,
    turned_queries,
    unknown_keys,
    with_preferred_ids,
)


@dataclass(frozen=True)
class MetaKG:
    categories: frozenset[str]
    triples: frozenset[tuple[str, str, str]]


@dataclass(frozen=True)
class RetrieverResult:
    status: str
    results: int
    schema_version: str | None
    biolink_version: str | None


def utc_today() -> str:
    return datetime.now(UTC).date().isoformat()


@dataclass(frozen=True)
class Lookup:
    status: str
    ids: frozenset[str]
    is_doubtful: bool
    schema_version: str | None
    biolink_version: str | None
    description: str | None
    checked_on: str = field(default_factory=utc_today)


@dataclass(frozen=True)
class CheckResult:
    id: str
    problems: list[str]
    retriever: list[RetrieverResult]


def parse_meta_kg(response: dict[str, Any]) -> MetaKG:
    return MetaKG(
        categories=frozenset(response["nodes"]),
        triples=frozenset((edge["subject"], edge["predicate"], edge["object"]) for edge in response["edges"]),
    )


def preferred_ids(response: dict[str, Any]) -> dict[str, str | None]:
    return {curie: entry["id"]["identifier"] if entry else None for curie, entry in response.items()}


def categories_by_id(response: dict[str, Any]) -> dict[str, list[str]]:
    return {curie: entry["type"] for curie, entry in response.items() if entry}


def normalized_ids(response: dict[str, Any]) -> dict[str, NormalizedId | None]:
    return {
        curie: NormalizedId(id=entry["id"]["identifier"], categories=entry["type"]) if entry else None
        for curie, entry in response.items()
    }


def parse_retriever_result(response: dict[str, Any]) -> RetrieverResult:
    return RetrieverResult(
        status=response["status"],
        results=len(read_results(response)),
        schema_version=response.get("schema_version"),
        biolink_version=response.get("biolink_version"),
    )


def read_results(response: dict[str, Any]) -> list[dict[str, Any]]:
    return (response.get("message") or {}).get("results") or []


def read_answer_ids(response: dict[str, Any], node_name: str) -> frozenset[str]:
    return frozenset(
        curie for result in read_results(response) for curie in result["node_bindings"][node_name]["ids"]
    )


def read_text(reply: dict[str, Any], key: str) -> str | None:
    value = reply.get(key)
    return value if isinstance(value, str) else None


def read_lookup(response: dict[str, Any], node_name: str) -> Lookup:
    # Retriever also says Failed for its own timeout, and UnsupportedConstraint when a tier is down
    return Lookup(
        status=response["status"],
        ids=read_answer_ids(response, node_name),
        is_doubtful=response["status"] != "Success",
        schema_version=read_text(response, "schema_version"),
        biolink_version=read_text(response, "biolink_version"),
        description=read_text(response, "description"),
    )


def read_failed_lookup(error: httpx.HTTPError) -> Lookup:
    status = type(error).__name__
    reply: dict[str, Any] = {}
    if isinstance(error, httpx.HTTPStatusError):
        status = f"HTTP {error.response.status_code}"
        reply = read_json_object(error.response)
    return Lookup(
        status=status,
        ids=frozenset(),
        is_doubtful=is_retryable(error),
        schema_version=read_text(reply, "schema_version"),
        biolink_version=read_text(reply, "biolink_version"),
        description=read_text(reply, "description"),
    )


def check_ids(gold: Gold, preferred: dict[str, str | None]) -> list[str]:
    problems = []
    for curie in gold.pinned_ids:
        normalized = preferred.get(curie)
        if normalized is None:
            problems.append(f"{curie} is unknown to Node Normalization")
        elif normalized != curie:
            problems.append(f"{curie} normalizes to {normalized}, use the preferred ID")
    return problems


def check_pinned_categories(gold: Gold, known_categories: dict[str, list[str]]) -> list[str]:
    return [
        f"{curie} is not a {category} in Node Normalization"
        for node in gold.nodes.values()
        for curie in node.ids
        # check_ids reports the unknown IDs
        if curie in known_categories
        for category in node.categories
        if category not in known_categories[curie]
    ]


def has_triple(meta_kg: MetaKG, subjects: list[str], predicates: list[str], objects: list[str]) -> bool:
    # The meta graph can list a symmetric predicate one way while Retriever answers both
    return any(
        (s, p, o) in meta_kg.triples or (p in SYMMETRIC_PREDICATES and (o, p, s) in meta_kg.triples)
        for s in subjects
        for p in predicates
        for o in objects
    )


def check_meta_kg(gold: Gold, meta_kg: MetaKG) -> list[str]:
    all_categories = dict.fromkeys(category for node in gold.nodes.values() for category in node.categories)
    problems = [
        f"unknown category {category}" for category in all_categories if category not in meta_kg.categories
    ]
    for edge in gold.edges:
        # unknown categories are already reported above
        subjects = [c for c in gold.nodes[edge.subject].categories if c in meta_kg.categories]
        objects = [c for c in gold.nodes[edge.object].categories if c in meta_kg.categories]
        if not subjects or not objects:
            continue
        missing = [
            predicate
            for predicate in edge.predicates
            if not has_triple(meta_kg, subjects, [predicate], objects)
        ]
        problems += [
            f"no meta graph edge for {predicate} between the allowed categories" for predicate in missing
        ]
        if len(missing) == len(edge.predicates):
            continue
        for category in subjects:
            if not has_triple(meta_kg, [category], edge.predicates, objects):
                problems.append(f"{category} on {edge.subject} fits no meta graph edge")
        for category in objects:
            if not has_triple(meta_kg, subjects, edge.predicates, [category]):
                problems.append(f"{category} on {edge.object} fits no meta graph edge")
        first = edge.predicates[0]
        if edge.qualifiers and first not in missing:
            if not has_triple(meta_kg, subjects[:1], [first], objects[:1]):
                problems.append(f"no meta graph edge for {first} between the first categories")
    return problems


def check_format(query: dict[str, Any]) -> list[str]:
    codes = trapi_errors(query)
    return [f"reasoner-validator: {code}" for code in codes] if codes else unknown_keys(query)


def check_retriever_result(result: RetrieverResult) -> list[str]:
    if result.status == "Success" and result.results > 0:
        return []
    return [f"Retriever returned {result.status} with {result.results} results"]


def check_turned_result(result: RetrieverResult) -> list[str]:
    return [
        f"works in one direction only, turned around {problem}" for problem in check_retriever_result(result)
    ]


def check_questions(questions: list[Question], client: httpx.Client) -> Iterator[CheckResult]:
    gold_by_id = {question.id: question.gold for question in questions if question.gold is not None}
    meta_kg = parse_meta_kg(get_meta_kg(client))
    pinned_ids = [curie for gold in gold_by_id.values() for curie in gold.pinned_ids]
    normalized_nodes = get_normalized_nodes(pinned_ids, client)
    preferred = preferred_ids(normalized_nodes)
    known_categories = categories_by_id(normalized_nodes)
    for question_id, gold in gold_by_id.items():
        runs = [(name, query, check_retriever_result) for name, query in gold_to_queries(gold)]
        runs += [(name, query, check_turned_result) for name, query in turned_queries(gold)]
        problems = check_ids(gold, preferred)
        problems += check_pinned_categories(gold, known_categories)
        problems += check_meta_kg(gold, meta_kg)
        problems += [f"{name}{problem}" for name, query, _ in runs for problem in check_format(query)]
        results = []
        if not problems:
            for name, query, check_result in runs:
                try:
                    result = parse_retriever_result(post_query(query, client))
                except httpx.HTTPError as error:
                    problems.append(f"{name}Retriever request failed: {error}")
                    continue
                results.append(result)
                problems += [f"{name}{problem}" for problem in check_result(result)]
        yield CheckResult(question_id, problems, results)


def is_json(query: dict[str, Any]) -> bool:
    try:
        json.dumps(query, ensure_ascii=False, allow_nan=False).encode()
    except ValueError:
        return False
    return True


def errors_and_curies(answer: Answer) -> tuple[list[str], list[str]]:
    if answer.refused:
        return [], []
    if answer.query is None:
        return ["error.petrel.no_query"], []
    if not is_json(answer.query):
        return ["error.petrel.not_json"], []
    codes = trapi_errors(answer.query)
    curies = [] if codes else pinned_curies(answer.query)
    return codes, curies


def run_lookup(query: dict[str, Any], client: httpx.Client) -> Lookup:
    node_name = answer_node(query)
    assert node_name is not None
    try:
        return read_lookup(post_query(query, client), node_name)
    except httpx.HTTPError as error:
        return read_failed_lookup(error)


def run_model_query(
    question_id: str, query: dict[str, Any], gold_query: dict[str, Any], client: httpx.Client
) -> Lookup:
    lookup = run_lookup(query, client)
    if not lookup.is_doubtful:
        return lookup
    gold_lookup = run_lookup(gold_query, client)
    if gold_lookup.status != "Success" or not gold_lookup.ids:
        raise ValueError(f"{question_id}: Retriever is not answering")
    return run_lookup(query, client)


def query_to_run(answer: Answer, errors: list[str]) -> dict[str, Any] | None:
    if answer.refused or answer.query is None or errors or answer_node(answer.query) is None:
        return None
    return as_lookup(answer.query)


def check_golds_in_use(golds: dict[str, Gold], preferred: dict[str, str | None]) -> None:
    problems = [
        f"{question_id}: {problem}"
        for question_id, gold in golds.items()
        for problem in check_ids(gold, preferred)
    ]
    if problems:
        raise ValueError("\n".join(problems))


def run_gold_query(question_id: str, query: dict[str, Any], client: httpx.Client) -> Lookup:
    lookup = run_lookup(query, client)
    if lookup.status != "Success":
        raise ValueError(f"{question_id}: the gold query returned {lookup.status}")
    if not lookup.ids:
        raise ValueError(f"{question_id}: the gold query returned no answers")
    return lookup


def compare_lookups(lookup: Lookup, gold_lookup: Lookup) -> Retrieved:
    return Retrieved(
        status=lookup.status,
        answers=len(lookup.ids),
        gold_answers=len(gold_lookup.ids),
        shared=len(lookup.ids & gold_lookup.ids),
        schema_version=lookup.schema_version,
        biolink_version=lookup.biolink_version,
        checked_on=lookup.checked_on,
        description=lookup.description,
    )


def annotate_answers(
    questions: list[Question], answers: list[Answer], client: httpx.Client
) -> Iterator[Answer]:
    question_by_id = {question.id: question for question in questions}
    unknown = sorted({answer.id for answer in answers if answer.id not in question_by_id})
    if unknown:
        raise ValueError(f"no question for these answers: {', '.join(unknown)}")
    checked = [errors_and_curies(answer) for answer in answers]
    queries = [query_to_run(answer, errors) for answer, (errors, _) in zip(answers, checked, strict=True)]
    golds = {
        answer.id: gold
        for answer, query in zip(answers, queries, strict=True)
        if query is not None and (gold := question_by_id[answer.id].gold) is not None
    }
    all_curies = {curie for _, curies in checked for curie in curies}
    all_curies.update(curie for gold in golds.values() for curie in gold.pinned_ids)
    normalized_nodes = get_normalized_nodes(sorted(all_curies), client)
    normalized = normalized_ids(normalized_nodes)
    preferred = preferred_ids(normalized_nodes)
    check_golds_in_use(golds, preferred)
    gold_queries = {question_id: gold_to_query(gold) for question_id, gold in golds.items()}
    gold_lookups = {
        question_id: run_gold_query(question_id, query, client) for question_id, query in gold_queries.items()
    }
    cache: dict[str, Lookup] = {}
    for answer, (errors, curies), query in zip(answers, checked, queries, strict=True):
        retrieved = None
        if query is not None and answer.id in golds:
            sent = with_preferred_ids(query, preferred)
            key = json.dumps(sent, sort_keys=True)
            if key not in cache:
                cache[key] = run_model_query(answer.id, sent, gold_queries[answer.id], client)
            retrieved = compare_lookups(cache[key], gold_lookups[answer.id])
        yield answer.model_copy(
            update={
                "trapi_errors": errors,
                "normalized": {curie: normalized[curie] for curie in curies},
                "retrieved": retrieved,
            }
        )
