from collections import Counter
from collections.abc import Iterable, Iterator
from enum import StrEnum
from itertools import permutations
from typing import Any

from ploverai.core.question import Gold, GoldEdge, GoldNode, Model, Question
from ploverai.core.trapi import read_qualifiers


class ErrorKind(StrEnum):
    INVALID_TRAPI = "invalid_trapi"
    WRONG_SHAPE = "wrong_shape"
    WRONG_ID = "wrong_id"
    WRONG_CATEGORY = "wrong_category"
    WRONG_LINK = "wrong_link"
    WRONG_DIRECTION = "wrong_direction"
    WRONG_QUALIFIER = "wrong_qualifier"
    MISSED_REFUSAL = "missed_refusal"
    WRONG_REFUSAL = "wrong_refusal"


class Answer(Model):
    id: str
    refused: bool
    query: dict[str, Any] | None = None
    raw: str = ""
    trapi_errors: list[str] | None = None
    normalized: dict[str, str | None] | None = None


class Score(Model):
    id: str
    correct: bool
    errors: list[ErrorKind]


class Tally(Model):
    total: int
    correct: int


class Summary(Model):
    total: int
    correct: int
    one_hop: Tally
    two_hop: Tally
    refusals: Tally
    wrong_refusals: int
    errors: dict[ErrorKind, int]


class NotAnnotatedError(Exception):
    def __init__(self, answer_id: str) -> None:
        super().__init__(f"{answer_id}: the answer has no trapi_errors or no normalized IDs")


def score(question: Question, answer: Answer) -> Score:
    errors = find_errors(question, answer)
    return Score(id=answer.id, correct=not errors, errors=errors)


def find_errors(question: Question, answer: Answer) -> list[ErrorKind]:
    if question.gold is None:
        return [] if answer.refused else [ErrorKind.MISSED_REFUSAL]
    if answer.refused:
        return [ErrorKind.WRONG_REFUSAL]
    if answer.trapi_errors is None or answer.normalized is None:
        raise NotAnnotatedError(answer.id)
    if answer.query is None or answer.trapi_errors:
        return [ErrorKind.INVALID_TRAPI]
    return compare_graphs(answer.query["message"]["query_graph"], question.gold, answer.normalized)


def compare_graphs(
    query_graph: dict[str, Any], gold: Gold, normalized: dict[str, str | None]
) -> list[ErrorKind]:
    qnodes = query_graph["nodes"]
    # The validator accepts a graph with no edges key.
    qedges = query_graph.get("edges", {}).values()
    if len(qnodes) != len(gold.nodes) or len(qedges) != len(gold.edges):
        return [ErrorKind.WRONG_SHAPE]
    candidates = []
    for gold_names in permutations(gold.nodes):
        gold_name_of = dict(zip(qnodes, gold_names, strict=True))
        node_pairs = [(qnode, gold.nodes[gold_name_of[name]]) for name, qnode in qnodes.items()]
        edge_pairs = pair_edges(qedges, gold.edges, gold_name_of)
        pins_fit = all(bool(gold_node.ids) or not qnode.get("ids") for qnode, gold_node in node_pairs)
        if edge_pairs is None or not pins_fit:
            continue
        found: set[ErrorKind] = set()
        for qnode, gold_node in node_pairs:
            found.update(node_errors(qnode, gold_node, normalized))
        for qedge, gold_edge in edge_pairs:
            found.update(edge_errors(qedge, gold_edge, gold_name_of))
        candidates.append([kind for kind in ErrorKind if kind in found])
    # Without a pinned node two mappings can tie, and node order must not decide which one wins.
    enum_order = list(ErrorKind)
    return min(
        candidates,
        key=lambda errors: (len(errors), [enum_order.index(kind) for kind in errors]),
        default=[ErrorKind.WRONG_SHAPE],
    )


def pair_edges(
    qedges: Iterable[dict[str, Any]], gold_edges: list[GoldEdge], gold_name_of: dict[str, str]
) -> list[tuple[dict[str, Any], GoldEdge]] | None:
    unpaired: dict[frozenset[str | None], GoldEdge] = {
        frozenset((edge.subject, edge.object)): edge for edge in gold_edges
    }
    pairs = []
    for qedge in qedges:
        ends = frozenset((gold_name_of.get(qedge["subject"]), gold_name_of.get(qedge["object"])))
        gold_edge = unpaired.pop(ends, None)
        if gold_edge is None:
            return None
        pairs.append((qedge, gold_edge))
    return pairs


def node_errors(
    qnode: dict[str, Any], gold_node: GoldNode, normalized: dict[str, str | None]
) -> Iterator[ErrorKind]:
    if {normalized.get(curie) for curie in qnode.get("ids", [])} != set(gold_node.ids):
        yield ErrorKind.WRONG_ID
    categories = set(qnode.get("categories", []))
    category_required = not gold_node.ids
    if not categories <= set(gold_node.categories) or (category_required and not categories):
        yield ErrorKind.WRONG_CATEGORY


def edge_errors(
    qedge: dict[str, Any], gold_edge: GoldEdge, gold_name_of: dict[str, str]
) -> Iterator[ErrorKind]:
    predicates = set(qedge.get("predicates", []))
    if not predicates or not predicates <= set(gold_edge.predicates):
        yield ErrorKind.WRONG_LINK
    if gold_name_of[qedge["subject"]] != gold_edge.subject and not gold_edge.either_direction:
        yield ErrorKind.WRONG_DIRECTION
    if read_qualifiers(qedge) != gold_edge.qualifiers:
        yield ErrorKind.WRONG_QUALIFIER


def score_answers(questions: list[Question], answers: list[Answer]) -> list[Score]:
    check_unique(answer.id for answer in answers)
    question_by_id = {question.id: question for question in questions}
    unknown = [answer.id for answer in answers if answer.id not in question_by_id]
    if unknown:
        raise ValueError(f"no question for these answers: {', '.join(unknown)}")
    return [score(question_by_id[answer.id], answer) for answer in answers]


def summarize(questions: list[Question], scores: list[Score]) -> Summary:
    check_unique(item.id for item in scores)
    score_by_id = {item.id: item for item in scores}
    missing = [question.id for question in questions if question.id not in score_by_id]
    if missing:
        raise ValueError(f"no score for these questions: {', '.join(missing)}")
    overall = tally([score_by_id[question.id] for question in questions])
    errors = Counter(error for question in questions for error in score_by_id[question.id].errors)
    return Summary(
        total=overall.total,
        correct=overall.correct,
        one_hop=tally([score_by_id[question.id] for question in questions if question.hops == 1]),
        two_hop=tally([score_by_id[question.id] for question in questions if question.hops == 2]),
        refusals=tally([score_by_id[question.id] for question in questions if question.kind == "refuse"]),
        wrong_refusals=errors[ErrorKind.WRONG_REFUSAL],
        errors=dict(errors),
    )


def tally(scores: list[Score]) -> Tally:
    return Tally(total=len(scores), correct=sum(item.correct for item in scores))


def check_unique(ids: Iterable[str]) -> None:
    repeated = [id_ for id_, count in Counter(ids).items() if count > 1]
    if repeated:
        raise ValueError(f"these IDs appear more than once: {', '.join(repeated)}")
