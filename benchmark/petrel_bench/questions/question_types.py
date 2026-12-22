from itertools import pairwise
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter

from petrel_bench.questions.question import Gold, GoldEdge, GoldNode, Model, Question, read_yaml


class QuestionType(Model):
    asks: str
    known: list[str] = Field(min_length=1)
    answer: list[str] = Field(min_length=1)
    answer_is: Literal["subject", "object"]
    predicates: list[str] = Field(min_length=1)
    also_right: list[str] = []
    qualifiers: list[dict[str, str]] = []


def load_question_types(path: Path) -> dict[str, QuestionType]:
    return read_yaml(path, TypeAdapter(dict[str, QuestionType]))


def build_gold(types: list[QuestionType], topic_id: str, topic_categories: list[str]) -> Gold:
    nodes = {"start": GoldNode(ids=[topic_id], categories=topic_categories)}
    if len(types) == 2:
        first, second = types
        shared = [category for category in first.answer if category in second.known]
        if not shared:
            raise ValueError("the second type cannot start from what the first one answers")
        nodes["middle"] = GoldNode(categories=shared)
    nodes["answer"] = GoldNode(categories=types[-1].answer)
    edges = []
    for (known, answer), question_type in zip(pairwise(nodes), types, strict=True):
        subject, object_ = (answer, known) if question_type.answer_is == "subject" else (known, answer)
        edges.append(
            GoldEdge(
                subject=subject,
                object=object_,
                predicates=question_type.predicates,
                also_right=question_type.also_right,
                qualifiers=question_type.qualifiers,
            )
        )
    return Gold(nodes=nodes, edges=edges)


def edge_parts(gold: Gold, edge: GoldEdge) -> dict[str, object]:
    return {
        "subject categories": gold.nodes[edge.subject].categories,
        "object categories": gold.nodes[edge.object].categories,
        "predicates": edge.predicates,
        "also_right": edge.also_right,
        "qualifiers": edge.qualifiers,
    }


def check_types(question: Question, table: dict[str, QuestionType]) -> list[str]:
    gold = question.gold
    if gold is None:
        return []
    unknown = [f"no question type is named {name}" for name in question.types if name not in table]
    if unknown:
        return unknown
    types = [table[name] for name in question.types]
    known = next(name for name, node in gold.nodes.items() if node.ids)
    start = gold.nodes[known]
    try:
        right_gold = build_gold(types, start.ids[0], start.categories)
    except ValueError as error:
        return [str(error)]
    problems = [
        f"{question.types[0]}: the known thing cannot be a {category}"
        for category in start.categories
        if category not in types[0].known
    ]
    remaining_edges = gold.edges.copy()
    for name, (right_known, right_answer), right_edge in zip(
        question.types, pairwise(right_gold.nodes), right_gold.edges, strict=True
    ):
        edge = next(edge for edge in remaining_edges if known in (edge.subject, edge.object))
        remaining_edges.remove(edge)
        answer = edge.object if edge.subject == known else edge.subject
        roles = {known: right_known, answer: right_answer}
        if (roles[edge.subject], roles[edge.object]) != (right_edge.subject, right_edge.object):
            answer_is = "subject" if right_edge.subject == right_answer else "object"
            problems.append(f"{name}: the answer must be the {answer_is}")
        parts = edge_parts(gold, edge)
        problems += [
            f"{name}: {part} must be {right}"
            for part, right in edge_parts(right_gold, right_edge).items()
            if parts[part] != right
        ]
        known = answer
    return problems
