from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from ploverai.clients.nodenorm import get_normalized_nodes
from ploverai.clients.retriever import get_meta_kg, post_query
from ploverai.clients.validator import trapi_errors
from ploverai.core.question import Gold, Question
from ploverai.core.score import Answer
from ploverai.core.trapi import gold_to_query, pinned_curies, unknown_keys


@dataclass(frozen=True)
class MetaKG:
    categories: frozenset[str]
    triples: frozenset[tuple[str, str, str]]


@dataclass(frozen=True)
class RetrieverResult:
    status: str
    results: int
    schema_version: str
    biolink_version: str


@dataclass(frozen=True)
class CheckResult:
    id: str
    problems: list[str]
    retriever: RetrieverResult | None


def parse_meta_kg(response: dict[str, Any]) -> MetaKG:
    return MetaKG(
        categories=frozenset(response["nodes"]),
        triples=frozenset((edge["subject"], edge["predicate"], edge["object"]) for edge in response["edges"]),
    )


def preferred_ids(response: dict[str, Any]) -> dict[str, str | None]:
    return {curie: entry["id"]["identifier"] if entry else None for curie, entry in response.items()}


def categories_by_id(response: dict[str, Any]) -> dict[str, list[str]]:
    return {curie: entry["type"] for curie, entry in response.items() if entry}


def parse_retriever_result(response: dict[str, Any]) -> RetrieverResult:
    return RetrieverResult(
        status=response["status"],
        results=len(response["message"]["results"]),
        schema_version=response["schema_version"],
        biolink_version=response["biolink_version"],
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


def has_triple(
    meta_kg: MetaKG, subjects: list[str], predicates: list[str], objects: list[str], either_direction: bool
) -> bool:
    return any(
        (s, p, o) in meta_kg.triples or (either_direction and (o, p, s) in meta_kg.triples)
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
        missing = []
        for predicate in edge.predicates:
            forward = has_triple(meta_kg, subjects, [predicate], objects, False)
            backward = has_triple(meta_kg, objects, [predicate], subjects, False)
            if not (forward and backward if edge.either_direction else forward):
                missing.append(predicate)
        problems += [
            f"no meta graph edge for {predicate} between the allowed categories" for predicate in missing
        ]
        if len(missing) == len(edge.predicates):
            continue
        for category in subjects:
            if not has_triple(meta_kg, [category], edge.predicates, objects, edge.either_direction):
                problems.append(f"{category} on {edge.subject} fits no meta graph edge")
        for category in objects:
            if not has_triple(meta_kg, subjects, edge.predicates, [category], edge.either_direction):
                problems.append(f"{category} on {edge.object} fits no meta graph edge")
        first = edge.predicates[0]
        if edge.qualifiers and first not in missing:
            if not has_triple(meta_kg, subjects[:1], [first], objects[:1], False):
                problems.append(f"no meta graph edge for {first} between the first categories")
    return problems


def check_retriever_result(result: RetrieverResult) -> list[str]:
    if result.status == "Success" and result.results > 0:
        return []
    return [f"Retriever returned {result.status} with {result.results} results"]


def check_questions(questions: list[Question], client: httpx.Client) -> Iterator[CheckResult]:
    gold_by_id = {question.id: question.gold for question in questions if question.gold is not None}
    meta_kg = parse_meta_kg(get_meta_kg(client))
    pinned_ids = [curie for gold in gold_by_id.values() for curie in gold.pinned_ids]
    normalized_nodes = get_normalized_nodes(pinned_ids, client)
    preferred = preferred_ids(normalized_nodes)
    known_categories = categories_by_id(normalized_nodes)
    for question_id, gold in gold_by_id.items():
        query = gold_to_query(gold)
        codes = trapi_errors(query)
        problems = check_ids(gold, preferred)
        problems += check_pinned_categories(gold, known_categories)
        problems += check_meta_kg(gold, meta_kg)
        problems += [f"reasoner-validator: {code}" for code in codes] if codes else unknown_keys(query)
        retriever = None
        if not problems:
            try:
                retriever = parse_retriever_result(post_query(query, client))
                problems = check_retriever_result(retriever)
            except httpx.HTTPError as error:
                problems = [f"Retriever request failed: {error}"]
        yield CheckResult(question_id, problems, retriever)


def errors_and_curies(answer: Answer) -> tuple[list[str], list[str]]:
    if answer.refused:
        return [], []
    if answer.query is None:
        return ["error.ploverai.no_query"], []
    codes = trapi_errors(answer.query)
    if codes:
        return codes, []
    return unknown_keys(answer.query), pinned_curies(answer.query)


def annotate_answers(answers: list[Answer], client: httpx.Client) -> list[Answer]:
    checked = [errors_and_curies(answer) for answer in answers]
    all_curies = sorted({curie for _, curies in checked for curie in curies})
    preferred = preferred_ids(get_normalized_nodes(all_curies, client))
    return [
        answer.model_copy(
            update={"trapi_errors": errors, "normalized": {curie: preferred[curie] for curie in curies}}
        )
        for answer, (errors, curies) in zip(answers, checked, strict=True)
    ]
