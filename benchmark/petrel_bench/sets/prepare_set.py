import json
import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import httpx
from pydantic import ValidationError

from petrel_bench.questions.question import Model, describe
from petrel_bench.questions.question_types import QuestionType
from petrel_bench.sets.drafts import (
    Ask,
    Draft,
    Reading,
    Slot,
    disagreements,
    draft_problems,
    plan_label,
    read_drafts,
    write_drafts,
)
from petrel_bench.sets.panel import build_items, prepare
from petrel_bench.sets.question_set import SetSettings
from petrel_bench.sets.review import (
    Item,
    ReviewFolder,
    hold_lock,
    items_text,
    now,
    read_items,
    rename_problem,
    replacing,
    unsaved_picks,
)
from petrel_bench.sets.workbook import check_folder, votes_text

# Gets the dropped plans, each with the count of its earlier replacements, and the topic IDs of this set
# to avoid. Gives back the new plans in the same order.
PickNew = Callable[[list[tuple[Slot, int]], set[str]], list[Slot]]


# A line of dropped-questions.jsonl: a dropped question with all it had when a new question took its ID.
# Its lines leave the other files, so this line is its only record.
class DroppedQuestion(Model):
    id: str
    replaced_at: str
    plan: Slot
    drafts: list[Draft]
    reader_checks: list[Reading]
    row: Item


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


# Gives each row decided drop a new plan with the same ID, so that the usual steps then make its drafts,
# reader checks and panel review. Only a set with such a row calls pick_new, which loads the graph.
# Order: pick every new plan first, so a failed pick changes no file. Then append one history line per row,
# remove the row's question file and the spreadsheet, and rewrite the drafts, the reader checks, the plans
# and, last, the rows. The panel step writes the spreadsheet again at the end of the run.
# Because the row leaves last, a rerun after a stop finds it again, and a history line that holds the same
# row shows that this line is already written. Finding an unfinished replacement by its old plan still
# being in the plans would fail for an other_meaning plan: it has no topic, so its new plan is the same.
def replace_dropped(
    folder: ReviewFolder, slots: list[Slot], pick_new: PickNew, echo: Callable[[str], None]
) -> list[Slot]:
    rows = read_items(folder.jsonl) if folder.jsonl.exists() else []
    slot_by_id = {slot.id: slot for slot in slots}
    # The panel step names a row that has no plan
    dropped = {
        row.id: row
        for row in rows
        if row.decision is not None and row.decision.pick == "drop" and row.id in slot_by_id
    }
    if not dropped:
        return slots
    # A restore after the replacement would put the old question's picks on the new row
    if unsaved := unsaved_picks(folder):
        raise ValueError(f"{unsaved}, then save and run petrel bench prepare again")
    # The spreadsheet is removed below, so a decision typed only in the Sheet would be lost. A set whose
    # first prepare stopped before the panel's end has no spreadsheet yet, and that is fine
    if folder.xlsx.exists():
        check_folder(folder)
    history = read_saved_lines(DroppedQuestion, folder.dropped)
    last_lines = {line.id: line for line in history}
    written = {id_ for id_, row in dropped.items() if id_ in last_lines and last_lines[id_].row == row}
    # After a stop, the plans may already hold the new plan, and the history line holds the old one
    old_plans = {id_: last_lines[id_].plan if id_ in written else slot_by_id[id_] for id_ in sorted(dropped)}
    # Each dropped row counts with its old plan, and the history line of this replacement is not an
    # earlier one, so a rerun after a stop gives the picker the same topics and counts
    set_plans = [old_plans.get(slot.id, slot) for slot in slots] + [line.plan for line in history]
    set_topic_ids = {plan.topic.id for plan in set_plans if plan.topic}
    replaced_before = Counter(line.id for line in history if line.row != dropped.get(line.id))
    for id_, old in old_plans.items():
        echo(f"{id_} was dropped, making a new {id_} ({plan_label(old)})")
    new_plans = pick_new([(old, replaced_before[id_]) for id_, old in old_plans.items()], set_topic_ids)
    new_ids = [plan.id for plan in new_plans]
    if new_ids != list(old_plans):
        raise ValueError(
            f"made new question plans for {', '.join(new_ids) or 'no ID'}, "
            f"but the dropped rows are {', '.join(old_plans)}"
        )
    drafts = read_saved_lines(Draft, folder.drafts)
    readings = read_saved_lines(Reading, folder.checks)
    with folder.dropped.open("a", encoding="utf-8") as file:
        for id_, old in old_plans.items():
            if id_ in written:
                continue
            line = DroppedQuestion(
                id=id_,
                replaced_at=now(),
                plan=old,
                drafts=[draft for draft in drafts if draft.id == id_],
                reader_checks=[reading for reading in readings if reading.id == id_],
                row=dropped[id_],
            )
            file.write(line_text(line))
            file.flush()
    for id_ in old_plans:
        (folder.questions / f"{id_}.yaml").unlink(missing_ok=True)
    # check_folder showed that it holds nothing the JSONL does not. Without it, a stop from here on makes
    # review and validate say to run prepare again, instead of showing the dropped row
    folder.xlsx.unlink(missing_ok=True)
    new_by_id = {plan.id: plan for plan in new_plans}
    slots = [new_by_id.get(slot.id, slot) for slot in slots]
    # replacing moves the files in this order, so the rows come last
    with replacing(folder.drafts, folder.checks, folder.plans, folder.jsonl) as temporaries:
        drafts_file, checks_file, plans_file, rows_file = temporaries
        kept_drafts = [draft for draft in drafts if draft.id not in old_plans]
        kept_readings = [reading for reading in readings if reading.id not in old_plans]
        drafts_file.write_text("".join(map(line_text, kept_drafts)), encoding="utf-8")
        checks_file.write_text("".join(map(line_text, kept_readings)), encoding="utf-8")
        plans_file.write_text("".join(map(line_text, slots)), encoding="utf-8")
        rows_file.write_text(items_text([row for row in rows if row.id not in old_plans]), encoding="utf-8")
    return slots


def prepare_set(
    folder: ReviewFolder,
    settings: SetSettings,
    pick: Callable[[], list[Slot]],
    pick_new: PickNew,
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
        slots = replace_dropped(folder, slots, pick_new, echo)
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
