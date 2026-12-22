from collections import Counter
from collections.abc import Iterable, Iterator
from enum import StrEnum
from itertools import permutations
from typing import Any

from petrel_bench.questions.question import Gold, GoldEdge, GoldNode, Model, Question
from petrel_core.trapi import INVERSE_PREDICATES, SYMMETRIC_PREDICATES, read_qualifiers


class ErrorKind(StrEnum):
    INVALID_TRAPI = "invalid_trapi"
    WRONG_SHAPE = "wrong_shape"
    WRONG_ID = "wrong_id"
    WRONG_CATEGORY = "wrong_category"
    WRONG_LINK = "wrong_link"
    WRONG_DIRECTION = "wrong_direction"
    WRONG_QUALIFIER = "wrong_qualifier"
    EXTRA_FILTER = "extra_filter"
    MISSED_REFUSAL = "missed_refusal"
    WRONG_REFUSAL = "wrong_refusal"
    RETRIEVER_FAILED = "retriever_failed"
    NO_ANSWERS = "no_answers"


RETRIEVER_ERRORS = {ErrorKind.RETRIEVER_FAILED, ErrorKind.NO_ANSWERS}


class Retrieved(Model):
    status: str
    answers: int
    gold_answers: int
    shared: int
    schema_version: str | None
    biolink_version: str | None
    checked_on: str
    description: str | None
    logged_errors: list[str]


class NormalizedId(Model):
    id: str
    categories: list[str]


class RunInfo(Model):
    model: str
    provider: str
    setup: str
    repeat: int
    asked_at: str
    input_tokens: int
    output_tokens: int
    cost: float
    finish_reason: str


class Answer(Model):
    id: str
    refused: bool
    query: dict[str, Any] | None = None
    raw: str = ""
    trapi_errors: list[str] | None = None
    normalized: dict[str, NormalizedId | None] | None = None
    retrieved: Retrieved | None = None
    services: dict[str, str] | None = None
    run: RunInfo | None = None


class Overlap(Model):
    precision: float
    recall: float
    f1: float


class Score(Model):
    id: str
    correct: bool
    errors: list[ErrorKind]
    read_by_hand: bool = False
    overlap: Overlap | None = None


class Tally(Model):
    total: int
    correct: int


class Summary(Model):
    answerable: Tally
    one_hop: Tally
    two_hop: Tally
    refusals: Tally
    wrong_refusals: int
    errors: dict[ErrorKind, int]
    read_by_hand: int
    overlap: Overlap | None


class NotAnnotatedError(Exception):
    def __init__(self, answer_id: str) -> None:
        super().__init__(
            f"{answer_id}: the answer has no trapi_errors, no normalized IDs or no Retriever result"
        )


def score(question: Question, answer: Answer) -> Score:
    errors = find_errors(question, answer)
    graph_errors = [error for error in errors if error not in RETRIEVER_ERRORS]
    retrieved = answer.retrieved
    has_gold_answers = bool(graph_errors) and retrieved is not None and is_half_shared(retrieved)
    return Score(
        id=answer.id,
        correct=not errors,
        errors=errors,
        read_by_hand=has_gold_answers or errors == [ErrorKind.NO_ANSWERS],
        overlap=None if question.gold is None else measure_overlap(retrieved),
    )


def is_half_shared(retrieved: Retrieved) -> bool:
    return retrieved.answers > 0 and retrieved.shared * 2 >= retrieved.answers


def measure_overlap(retrieved: Retrieved | None) -> Overlap:
    if retrieved is None or retrieved.shared == 0:
        return Overlap(precision=0.0, recall=0.0, f1=0.0)
    return Overlap(
        precision=retrieved.shared / retrieved.answers,
        recall=retrieved.shared / retrieved.gold_answers,
        f1=2 * retrieved.shared / (retrieved.answers + retrieved.gold_answers),
    )


def find_errors(question: Question, answer: Answer) -> list[ErrorKind]:
    if question.gold is None:
        return [] if answer.refused else [ErrorKind.MISSED_REFUSAL]
    if answer.refused:
        return [ErrorKind.WRONG_REFUSAL]
    if answer.trapi_errors is None or answer.normalized is None:
        raise NotAnnotatedError(answer.id)
    if answer.query is None or answer.trapi_errors:
        return [ErrorKind.INVALID_TRAPI]
    errors = compare_graphs(answer.query["message"]["query_graph"], question.gold, answer.normalized)
    if answer.retrieved is None:
        if not errors:
            raise NotAnnotatedError(answer.id)
        return errors
    if answer.retrieved.status != "Success":
        errors.append(ErrorKind.RETRIEVER_FAILED)
    elif answer.retrieved.answers == 0:
        errors.append(ErrorKind.NO_ANSWERS)
    return errors


def compare_graphs(
    query_graph: dict[str, Any], gold: Gold, normalized: dict[str, NormalizedId | None]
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
    qnode: dict[str, Any], gold_node: GoldNode, normalized: dict[str, NormalizedId | None]
) -> Iterator[ErrorKind]:
    known = [normalized.get(curie) for curie in qnode.get("ids", [])]
    id_is_right = {item and item.id for item in known} == set(gold_node.ids)
    if not id_is_right:
        yield ErrorKind.WRONG_ID
    allowed = set(gold_node.categories)
    if known:
        allowed |= set.intersection(*(set(item.categories if item else []) for item in known))
    categories = set(qnode.get("categories", []))
    category_required = not gold_node.ids
    # A right ID already pins the node, so its categories cannot make the answer wrong
    if not (id_is_right and gold_node.ids) and (
        not categories <= allowed or (category_required and not categories)
    ):
        yield ErrorKind.WRONG_CATEGORY
    if qnode.get("constraints"):
        yield ErrorKind.EXTRA_FILTER


def edge_errors(
    qedge: dict[str, Any], gold_edge: GoldEdge, gold_name_of: dict[str, str]
) -> Iterator[ErrorKind]:
    predicates = set(qedge.get("predicates", []))
    right = set(gold_edge.right_predicates)
    listed = predicates & right
    inverse = {item for item in predicates if INVERSE_PREDICATES.get(item) in right}
    if not predicates or predicates - listed - inverse:
        yield ErrorKind.WRONG_LINK
    qualifiers = read_qualifiers(qedge)
    # Qualifiers such as inhibition mean something else when subject and object swap
    may_turn = set() if qualifiers or gold_edge.qualifiers else inverse | (predicates & SYMMETRIC_PREDICATES)
    is_turned = gold_name_of[qedge["subject"]] != gold_edge.subject
    wrong_way = predicates - may_turn if is_turned else inverse - listed
    if wrong_way:
        yield ErrorKind.WRONG_DIRECTION
    if bool(qualifiers) != bool(gold_edge.qualifiers) or any(
        item not in gold_edge.qualifiers for item in qualifiers
    ):
        yield ErrorKind.WRONG_QUALIFIER
    if any(value for key, value in qedge.get("constraints", {}).items() if key != "qualifiers"):
        yield ErrorKind.EXTRA_FILTER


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
    without_overlap = [
        question.id
        for question in questions
        if question.kind == "answer" and score_by_id[question.id].overlap is None
    ]
    if without_overlap:
        raise ValueError(f"no overlap in the scores of these questions: {', '.join(without_overlap)}")
    errors = Counter(error for question in questions for error in score_by_id[question.id].errors)
    overlaps = [
        overlap for question in questions if (overlap := score_by_id[question.id].overlap) is not None
    ]
    return Summary(
        answerable=tally([score_by_id[question.id] for question in questions if question.kind == "answer"]),
        one_hop=tally([score_by_id[question.id] for question in questions if question.hops == 1]),
        two_hop=tally([score_by_id[question.id] for question in questions if question.hops == 2]),
        refusals=tally([score_by_id[question.id] for question in questions if question.kind == "refuse"]),
        wrong_refusals=errors[ErrorKind.WRONG_REFUSAL],
        errors=dict(errors),
        read_by_hand=sum(score_by_id[question.id].read_by_hand for question in questions),
        overlap=mean_overlap(overlaps),
    )


def mean_overlap(overlaps: list[Overlap]) -> Overlap | None:
    if not overlaps:
        return None
    return Overlap(
        precision=sum(item.precision for item in overlaps) / len(overlaps),
        recall=sum(item.recall for item in overlaps) / len(overlaps),
        f1=sum(item.f1 for item in overlaps) / len(overlaps),
    )


def tally(scores: list[Score]) -> Tally:
    return Tally(total=len(scores), correct=sum(item.correct for item in scores))


def check_unique(ids: Iterable[str]) -> None:
    repeated = [id_ for id_, count in Counter(ids).items() if count > 1]
    if repeated:
        raise ValueError(f"these IDs appear more than once: {', '.join(repeated)}")
