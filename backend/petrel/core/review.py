import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pydantic import ValidationError, model_validator

from petrel.core.question import Model, describe

Pick = Literal["A", "B", "fix", "drop"]
Side = Literal["A", "B"]


class Field(Model):
    label: str
    text: str


class Opinion(Model):
    pick: Pick
    reason: str
    fix: dict[str, str] | None = None


class PanelReview(Model):
    reviewer: str
    first: Opinion
    final: Opinion


class Recommendation(Model):
    by: str
    votes: dict[Pick, int]
    pick: Pick
    reason: str
    fix: dict[str, str] | None = None


class Decision(Model):
    by: str
    pick: Pick
    fix: dict[str, str] | None = None
    fix_source: Literal["chair", "A", "B", "own"] | None = None
    edited: bool = False
    note: str = ""
    at: str


class Item(Model):
    id: str
    kind: Literal["question_pair"]
    context: list[Field]
    sides: dict[Side, list[Field]]
    editable: list[str]
    authors: dict[Side, str]
    panel: list[PanelReview] = []
    recommendation: Recommendation | None = None
    decision: Decision | None = None

    @model_validator(mode="after")
    def check_sides(self) -> Self:
        if set(self.sides) != {"A", "B"}:
            raise ValueError("sides need both A and B")
        if set(self.authors) != {"A", "B"}:
            raise ValueError("authors need both A and B")
        return self


@dataclass(frozen=True)
class ReviewFolder:
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def jsonl(self) -> Path:
        return self.path / f"{self.name}.jsonl"

    @property
    def xlsx(self) -> Path:
        return self.path / f"{self.name}.xlsx"

    @property
    def recovery(self) -> Path:
        return self.path / f"{self.name}.recovery.jsonl"

    @property
    def lock(self) -> Path:
        return self.path / f"{self.name}.lock"


def open_folder(path: Path) -> ReviewFolder:
    if not path.is_dir():
        raise ValueError(f"review folder {path} does not exist")
    return ReviewFolder(path)


def read_items(path: Path) -> list[Item]:
    items = []
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                items.append(Item.model_validate_json(line))
            except ValidationError as error:
                raise ValueError(f"{path.name} line {number}: {describe(error)}") from error
    return items


def write_items(items: list[Item], path: Path) -> None:
    text = "".join(json.dumps(item.model_dump(mode="json"), ensure_ascii=False) + "\n" for item in items)
    # The temporary file shares the folder so os.replace stays on one disk and never leaves half a file
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


@contextmanager
def hold_lock(folder: ReviewFolder) -> Iterator[None]:
    try:
        descriptor = os.open(folder.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise ValueError(
            f"another review or prepare is using {folder.path}. If none is running, remove {folder.lock}"
        ) from None
    os.close(descriptor)
    try:
        yield
    finally:
        folder.lock.unlink(missing_ok=True)


def _fix_problems(what: str, pick: Pick, fix: dict[str, str] | None, editable: list[str]) -> list[str]:
    if pick != "fix":
        return [f"the {what} is {pick} but has fixed text"] if fix is not None else []
    if fix is None:
        return [f"the {what} is fix but has no fixed text"]
    problems = []
    for label in editable:
        if label not in fix:
            problems.append(f"the fixed text has no '{label}'")
        elif label == "question" and not fix[label].strip():
            problems.append("the fixed 'question' is empty")
    return problems


def item_problems(items: list[Item]) -> list[str]:
    problems = []
    seen: set[str] = set()
    for item in items:
        found = []
        if item.id in seen:
            found.append("another item has the same id")
        seen.add(item.id)
        if item.authors["A"] == item.authors["B"]:
            found.append("A and B have the same author")
        for review in item.panel:
            for opinion in (review.first, review.final):
                found += _fix_problems(
                    f"opinion of {review.reviewer}", opinion.pick, opinion.fix, item.editable
                )
        if item.recommendation is not None:
            found += _fix_problems(
                "recommendation", item.recommendation.pick, item.recommendation.fix, item.editable
            )
        if item.decision is not None:
            if not item.decision.by.strip():
                found.append("the decision has no name in 'by'")
            found += _fix_problems("decision", item.decision.pick, item.decision.fix, item.editable)
        problems += [f"{item.id}: {text}" for text in dict.fromkeys(found)]
    return problems
