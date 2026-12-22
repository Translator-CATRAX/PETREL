import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from pydantic import ValidationError, model_validator

from petrel_bench.questions.question import Model, describe

Pick = Literal["A", "B", "fix", "drop"]
Side = Literal["A", "B"]
UNWRITABLE: re.Pattern[str] = ILLEGAL_CHARACTERS_RE
HIDDEN_PREFIXES = ("~$", ".")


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

    @property
    def settings(self) -> Path:
        return self.path / "settings.json"

    @property
    def plans(self) -> Path:
        return self.path / "question-plans.jsonl"

    @property
    def drafts(self) -> Path:
        return self.path / "drafts.jsonl"

    @property
    def checks(self) -> Path:
        return self.path / "reader-checks.jsonl"

    @property
    def questions(self) -> Path:
        return self.path / "questions"

    @property
    def dropped(self) -> Path:
        return self.path / "dropped-questions.jsonl"


# The time of a decision, and of a dropped question's replacement
def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_folder(path: Path) -> ReviewFolder:
    if not path.is_dir():
        raise ValueError(f"question set {path} does not exist")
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


def items_text(items: list[Item]) -> str:
    return "".join(json.dumps(item.model_dump(mode="json"), ensure_ascii=False) + "\n" for item in items)


@contextmanager
def replacing(*paths: Path) -> Iterator[list[Path]]:
    temporaries: list[Path] = []
    try:
        # Each temporary file shares its folder so os.replace stays on one disk and never leaves half a file
        for path in paths:
            descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
            os.close(descriptor)
            temporaries.append(Path(name))
        yield temporaries
        for temporary, path in zip(temporaries, paths, strict=True):
            os.replace(temporary, path)
    except BaseException:
        for temporary in temporaries:
            temporary.unlink(missing_ok=True)
        raise


def write_items(items: list[Item], path: Path) -> None:
    with replacing(path) as [temporary]:
        temporary.write_text(items_text(items), encoding="utf-8")


@contextmanager
def hold_lock(folder: ReviewFolder) -> Iterator[None]:
    try:
        descriptor = os.open(folder.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise ValueError(
            f"another petrel command is using {folder.path}. If none is running, remove {folder.lock}"
        ) from None
    os.close(descriptor)
    try:
        yield
    finally:
        folder.lock.unlink(missing_ok=True)


def unsaved_picks(folder: ReviewFolder) -> str | None:
    if not folder.recovery.exists():
        return None
    return f"unsaved picks in {folder.recovery}, run petrel bench review to restore or discard them"


def other_files(folder: ReviewFolder, suffixes: tuple[str, ...]) -> list[str]:
    known = {folder.plans.name, folder.drafts.name, folder.checks.name, folder.dropped.name, folder.xlsx.name}
    return [
        path.name
        for path in sorted(folder.path.iterdir())
        # Excel writes ~$<name> while a file is open, and macOS writes ._<name> on some drives
        if path.suffix in suffixes and path.name not in known and not path.name.startswith(HIDDEN_PREFIXES)
    ]


def rename_problem(folder: ReviewFolder) -> str | None:
    if folder.jsonl.exists():
        return None
    found = other_files(folder, (".jsonl", ".xlsx"))
    # A recovery file alone shows no rename, but it is named so that it moves with the rows
    if all(name.endswith(".recovery.jsonl") for name in found):
        return None
    return (
        f"{folder.jsonl.name} is missing, and the folder holds {', '.join(found)}. "
        "Rename the folder back, or rename these files to match the folder name"
    )


def clean(text: str) -> str:
    # openpyxl refuses these control characters, so one of them would stop every write of the spreadsheet
    return UNWRITABLE.sub(" ", text)


def unwritable_fields(value: object, path: str = "") -> list[str]:
    children: list[tuple[object, object]]
    if isinstance(value, str):
        return [path] if UNWRITABLE.search(value) else []
    if isinstance(value, Field):
        return unwritable_fields(value.text, path)
    if isinstance(value, Model):
        children = [(name, getattr(value, name)) for name in type(value).model_fields]
    elif isinstance(value, dict):
        children = list(value.items())
    elif isinstance(value, list):
        # A field is named by its label, as in the spreadsheet
        children = [
            (inner.label if isinstance(inner, Field) else number, inner) for number, inner in enumerate(value)
        ]
    else:
        return []
    return [
        found
        for key, inner in children
        for found in unwritable_fields(inner, f"{path}.{key}" if path else str(key))
    ]


def fix_problems(what: str, pick: Pick, fix: dict[str, str] | None, editable: list[str]) -> list[str]:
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
                found += fix_problems(
                    f"opinion of {review.reviewer}", opinion.pick, opinion.fix, item.editable
                )
        if item.recommendation is not None:
            found += fix_problems(
                "recommendation", item.recommendation.pick, item.recommendation.fix, item.editable
            )
        if item.decision is not None:
            if not item.decision.by.strip():
                found.append("the decision has no name in 'by'")
            found += fix_problems("decision", item.decision.pick, item.decision.fix, item.editable)
        found += [
            f"{path} has a character that a spreadsheet cannot hold" for path in unwritable_fields(item)
        ]
        problems += [f"{item.id}: {text}" for text in dict.fromkeys(found)]
    return problems
