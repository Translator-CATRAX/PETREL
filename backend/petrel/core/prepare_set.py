import json
import os
from collections.abc import Callable
from pathlib import Path

import httpx
from pydantic import ValidationError

from petrel.core.drafts import (
    Ask,
    Draft,
    Reading,
    Slot,
    disagreements,
    draft_problems,
    read_drafts,
    write_drafts,
)
from petrel.core.panel import build_items, prepare
from petrel.core.question import Model, describe
from petrel.core.question_set import SetSettings
from petrel.core.question_types import QuestionType
from petrel.core.review import ReviewFolder, hold_lock, rename_problem, replacing
from petrel.core.workbook import votes_text


def line_text(record: Model) -> str:
    return json.dumps(record.model_dump(mode="json"), ensure_ascii=False) + "\n"


def parse_lines[T: Model](model: type[T], path: Path, text: str) -> list[T]:
    records = []
    # Only a newline ends a line here, and a model's text can hold other line breaks such as U+2028
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            records.append(model.model_validate_json(line))
        except ValidationError as error:
            raise ValueError(f"{path.name} line {number}: {describe(error)}") from error
    return records


def read_saved_lines[T: Model](model: type[T], path: Path) -> list[T]:
    if not path.exists():
        return []
    data = path.read_bytes()
    saved = data.rfind(b"\n") + 1
    if saved < len(data):
        # A stop in the middle of an append leaves a last line without its newline, so that call is made again
        os.truncate(path, saved)
    return parse_lines(model, path, data[:saved].decode("utf-8"))


def prepare_set(
    folder: ReviewFolder,
    settings: SetSettings,
    pick: Callable[[], list[Slot]],
    table: dict[str, QuestionType],
    prompts: Path,
    ask: Ask,
    nameres: httpx.Client,
    echo: Callable[[str], None],
) -> int:
    if problem := rename_problem(folder):
        raise ValueError(problem)
    with hold_lock(folder):
        if folder.plans.exists():
            slots = parse_lines(Slot, folder.plans, folder.plans.read_text(encoding="utf-8"))
        else:
            slots = pick()
            with replacing(folder.plans) as [temporary]:
                temporary.write_text("".join(map(line_text, slots)), encoding="utf-8")
            echo(f"picked {len(slots)} random topics")
        if len(slots) != settings.count or any(slot.split != settings.split for slot in slots):
            raise ValueError(
                f"{folder.plans.name} does not hold the {settings.count} {settings.split} questions "
                f"that {folder.settings.name} asks for, make a new set"
            )
        slot_by_id = {slot.id: slot for slot in slots}

        drafts = read_saved_lines(Draft, folder.drafts)
        done_drafts = {(draft.id, draft.writer) for draft in drafts}
        with folder.drafts.open("a", encoding="utf-8") as file:
            for draft in write_drafts(slots, table, prompts, done_drafts, ask, echo):
                file.write(line_text(draft))
                file.flush()
                drafts.append(draft)
                for problem in draft_problems(slot_by_id[draft.id], draft):
                    echo(f"{draft.id}, {draft.writer}: {problem}")

        readings = read_saved_lines(Reading, folder.checks)
        done_readings = {(reading.id, reading.writer, reading.reader) for reading in readings}
        with folder.checks.open("a", encoding="utf-8") as file:
            for reading in read_drafts(slot_by_id, drafts, table, prompts, done_readings, nameres, ask, echo):
                file.write(line_text(reading))
                file.flush()
                readings.append(reading)
                for found in disagreements(slot_by_id[reading.id], reading):
                    echo(f"{reading.id}, {reading.writer}, {reading.reader}: {found}")

        reviewed = 0
        for item in prepare(folder, build_items(slots, drafts, readings, table), ask, prompts, echo):
            # prepare yields only the rows the panel has just reviewed
            assert item.recommendation is not None
            echo(f"{item.id}: {item.recommendation.pick} ({votes_text(item.recommendation.votes)})")
            reviewed += 1
    return reviewed
