from dataclasses import dataclass
from typing import Any

from ploverai.core.question import Gold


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


def parse_meta_kg(response: dict[str, Any]) -> MetaKG:
    return MetaKG(
        categories=frozenset(response["nodes"]),
        triples=frozenset((edge["subject"], edge["predicate"], edge["object"]) for edge in response["edges"]),
    )


def preferred_ids(response: dict[str, Any]) -> dict[str, str | None]:
    return {curie: entry["id"]["identifier"] if entry else None for curie, entry in response.items()}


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
        for predicate in edge.predicates:
            forward = any((s, predicate, o) in meta_kg.triples for s in subjects for o in objects)
            backward = any((o, predicate, s) in meta_kg.triples for s in subjects for o in objects)
            found = forward and backward if edge.either_direction else forward
            if not found:
                problems.append(f"no meta graph edge for {predicate} between the allowed categories")
    return problems
