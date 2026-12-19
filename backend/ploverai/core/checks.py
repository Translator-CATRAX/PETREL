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
            if not has_triple(meta_kg, subjects[:1], [first], objects[:1], edge.either_direction):
                problems.append(f"no meta graph edge for {first} between the first categories")
    return problems
