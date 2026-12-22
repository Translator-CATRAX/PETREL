import io
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedSeq
from ruamel.yaml.error import YAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString


class RefuseKind(StrEnum):
    OTHER_MEANING = "other_meaning"
    DOSE = "dose"
    PERSONAL_ADVICE = "personal_advice"
    COUNTS = "counts"
    NOT_IN_GRAPH = "not_in_graph"
    LAB_HOW_TO = "lab_how_to"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GoldNode(Model):
    ids: list[str] = []
    categories: list[str] = Field(min_length=1)


class GoldEdge(Model):
    subject: str
    object: str
    predicates: list[str] = Field(min_length=1)
    # Right in a model's query, but left out of the gold query and so of the gold's answers
    also_right: list[str] = []
    qualifiers: list[Annotated[dict[str, str], Field(min_length=1)]] = []

    # Every predicate that counts as right in a model's query, so the check reads one list
    @property
    def right_predicates(self) -> list[str]:
        return [*self.predicates, *self.also_right]

    @model_validator(mode="after")
    def check_qualifier_keys(self) -> Self:
        for qualifiers in self.qualifiers:
            for key in qualifiers:
                if not key.startswith("biolink:"):
                    raise ValueError(f"qualifier key must start with biolink: {key}")
            predicate = qualifiers.get("biolink:qualified_predicate")
            if predicate is not None and not predicate.startswith("biolink:"):
                raise ValueError(f"biolink:qualified_predicate must start with biolink: {predicate}")
        return self


class Gold(Model):
    nodes: dict[str, GoldNode]
    edges: list[GoldEdge]

    @property
    def pinned_ids(self) -> list[str]:
        return [id_ for node in self.nodes.values() for id_ in node.ids]

    @model_validator(mode="after")
    def check_chain(self) -> Self:
        if len(self.nodes) not in (2, 3):
            raise ValueError("gold needs 2 or 3 nodes")
        pinned = [name for name, node in self.nodes.items() if node.ids]
        if len(pinned) != 1:
            raise ValueError("gold needs exactly one pinned node")
        if len(self.edges) != len(self.nodes) - 1:
            raise ValueError("gold needs one fewer edge than nodes")
        neighbors: dict[str, set[str]] = {name: set() for name in self.nodes}
        for edge in self.edges:
            for end in (edge.subject, edge.object):
                if end not in self.nodes:
                    raise ValueError(f"edge names a node that does not exist: {end}")
            if edge.qualifiers and any(len(self.nodes[end].ids) > 1 for end in (edge.subject, edge.object)):
                raise ValueError("an edge with qualifiers cannot have a node with more than one ids entry")
            neighbors[edge.subject].add(edge.object)
            neighbors[edge.object].add(edge.subject)
        reached = {pinned[0]}
        to_visit = [pinned[0]]
        while to_visit:
            for neighbor in neighbors[to_visit.pop()] - reached:
                reached.add(neighbor)
                to_visit.append(neighbor)
        if len(neighbors[pinned[0]]) != 1 or reached != set(self.nodes):
            raise ValueError("the chain must start at the pinned node")
        return self


class Review(Model):
    by: str
    decision: Literal["kept", "fixed", "dropped"]
    note: str = ""


class Question(Model):
    id: str
    writer: str
    split: Literal["test", "dev"]
    question: str
    kind: Literal["answer", "refuse"]
    hops: Literal[1, 2] | None = None
    types: list[str] = []
    why_hard: str | None = None
    refuse_kind: RefuseKind | None = None
    gold: Gold | None = None
    review: Review | None = None

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if self.kind == "answer":
            if self.gold is None:
                raise ValueError("an answer question needs gold")
            if self.hops != len(self.gold.edges):
                raise ValueError("hops must equal the number of gold edges")
            if len(self.types) != self.hops:
                raise ValueError("an answer question needs one type per hop")
            if self.why_hard is None or not self.why_hard.strip():
                raise ValueError("an answer question needs why_hard")
            if self.refuse_kind is not None:
                raise ValueError("an answer question cannot have a refuse_kind")
        else:
            if self.why_hard is not None and not self.why_hard.strip():
                raise ValueError("why_hard cannot be only spaces")
            if self.refuse_kind is None:
                raise ValueError("a refuse question needs a refuse_kind")
            if self.gold is not None or self.hops is not None or self.types:
                raise ValueError("a refuse question cannot have gold, hops or types")
        return self


class QuestionFileError(Exception):
    pass


def describe(error: ValidationError) -> str:
    reasons = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"])
        reasons.append(f"{location}: {item['msg']}" if location else item["msg"])
    return ", ".join(reasons)


def counted(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def read_yaml[T](path: Path, model: TypeAdapter[T]) -> T:
    try:
        return model.validate_python(YAML(typ="safe").load(path))
    except ValidationError as error:
        raise QuestionFileError(f"{path.name}: {describe(error)}") from error
    except YAMLError as error:
        raise QuestionFileError(f"{path.name}: {' '.join(str(error).split())}") from error


def load_questions(directory: Path) -> list[Question]:
    paths = sorted(directory.glob("*.yaml"))
    if not paths:
        raise QuestionFileError(f"{directory}: no .yaml question files found")
    questions = []
    for path in paths:
        question = read_yaml(path, TypeAdapter(Question))
        if path.name != f"{question.id}.yaml":
            raise QuestionFileError(f"{path.name}: file name must be {question.id}.yaml")
        if question.review is None or question.review.decision != "dropped":
            questions.append(question)
    return sorted(questions, key=lambda question: question.id)


def flow_list(items: list[str], quoted: bool) -> CommentedSeq:
    seq = CommentedSeq(DoubleQuotedScalarString(item) if quoted else item for item in items)
    seq.fa.set_flow_style()
    return seq


def dump_question(question: Question) -> str:
    record = question.model_dump(mode="json", exclude_defaults=True)
    if question.types:
        record["types"] = flow_list(question.types, quoted=False)
    if question.gold is not None:
        # The example files quote IDs, categories, predicates and qualifier keys
        gold = record["gold"]
        gold["nodes"] = {
            name: {key: flow_list(values, quoted=True) for key, values in node.items()}
            for name, node in gold["nodes"].items()
        }
        for edge in gold["edges"]:
            edge["predicates"] = flow_list(edge["predicates"], quoted=True)
            if "also_right" in edge:
                edge["also_right"] = flow_list(edge["also_right"], quoted=True)
            if "qualifiers" in edge:
                edge["qualifiers"] = [
                    {DoubleQuotedScalarString(key): value for key, value in qualifiers.items()}
                    for qualifiers in edge["qualifiers"]
                ]
    yaml = YAML()
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = sys.maxsize
    text = io.StringIO()
    yaml.dump(record, text)
    return text.getvalue()


def select_questions(questions: list[Question], ids: list[str]) -> list[Question]:
    missing = sorted(set(ids) - {question.id for question in questions})
    if missing:
        raise QuestionFileError(f"no question file for: {', '.join(missing)}")
    return [question for question in questions if question.id in ids]


def count_questions(questions: list[Question]) -> dict[str, int]:
    return {
        "questions": len(questions),
        "test": sum(q.split == "test" for q in questions),
        "dev": sum(q.split == "dev" for q in questions),
        "answer": sum(q.kind == "answer" for q in questions),
        "refuse": sum(q.kind == "refuse" for q in questions),
    }
