import shutil
import tempfile
from pathlib import Path
from typing import Literal

from petrel.core.drafts import Slot
from petrel.core.panel import SIDES, slot_context
from petrel.core.question import Question, Review, dump_question
from petrel.core.review import Decision, Item, Pick, ReviewFolder, Side, item_problems
from petrel.core.workbook import PICKS, is_decision_column

DECISIONS: dict[Pick, Literal["kept", "fixed", "dropped"]] = {
    "A": "kept",
    "B": "kept",
    "fix": "fixed",
    "drop": "dropped",
}


def stripped(fields: dict[str, str]) -> dict[str, str]:
    return {label: text.strip() for label, text in fields.items()}


def sheet_decision(item: Item, row: dict[str, str], at: str) -> Decision | None:
    text = row.get("decision", "")
    if not text:
        # The rewritten spreadsheet would lose a note, a name or a fixed text that has no decision to hold it
        if any(cell for column, cell in row.items() if is_decision_column(column)):
            raise ValueError(f"{item.id}: the decision is empty but the note, name or fixed text is filled")
        return None
    pick = next((choice for choice in PICKS if choice == text), None)
    if pick is None:
        raise ValueError(f'{item.id}: the decision must be A, B, fix or drop, not "{text}"')
    finals = {label: row.get(f"final {label}", "") for label in item.editable}
    fix = finals if pick == "fix" or any(finals.values()) else None
    decision = Decision(by=row.get("decided by", ""), pick=pick, fix=fix, note=row.get("note", ""), at=at)
    if fix is None:
        return decision
    if item.decision is not None and item.decision.fix == fix:
        # Only the note or the name changed, so the text still comes from where it came from
        return decision.model_copy(
            update={"fix_source": item.decision.fix_source, "edited": item.decision.edited}
        )
    chair_fix = item.recommendation.fix if item.recommendation else None
    # A sheet can add or drop the spaces and line breaks around a cell's text
    from_chair = chair_fix is not None and stripped(fix) == stripped(chair_fix)
    return decision.model_copy(update={"fix_source": "chair" if from_chair else "own"})


def copy_decisions(items: list[Item], rows: list[dict[str, str]], ids: set[str], at: str) -> list[Item]:
    copied = [
        item.model_copy(update={"decision": sheet_decision(item, row, at)}) if item.id in ids else item
        for item, row in zip(items, rows, strict=True)
    ]
    problems = item_problems(copied)
    if problems:
        raise ValueError("\n".join(problems))
    return copied


def side_fields(item: Item, side: Side) -> dict[str, str]:
    return {field.label: field.text for field in item.sides[side]}


def written_side(item: Item) -> Side | None:
    # A, or B when A was skipped
    return next((side for side in SIDES if side_fields(item, side).get("question", "").strip()), None)


def fix_writer(item: Item, decision: Decision) -> str:
    match decision.fix_source:
        case "A" | "B" as side:
            return item.authors[side]
        case "own":
            return decision.by
        case "chair" if item.recommendation is not None:
            return item.recommendation.by
    raise ValueError("cannot tell who wrote the fixed text")


def saved_question(slot: Slot, item: Item, decision: Decision) -> Question | None:
    if decision.pick == "fix":
        fields, source, writer = decision.fix or {}, "the fix", fix_writer(item, decision)
    else:
        # A dropped question keeps its text as a record
        side = written_side(item) if decision.pick == "drop" else decision.pick
        if side is None:
            return None
        fields, source, writer = side_fields(item, side), side, item.authors[side]
    question, why_hard = fields.get("question", ""), fields.get("why hard", "")
    if not question.strip():
        raise ValueError(f"the 'question' of {source} is empty")
    if slot.kind == "answer" and not why_hard.strip():
        raise ValueError(f"the 'why hard' of {source} is empty")
    if decision.edited:
        writer += f" edited by {decision.by}"
    return Question(
        id=slot.id,
        writer=writer,
        split=slot.split,
        question=question,
        kind=slot.kind,
        hops=len(slot.gold.edges) if slot.gold else None,
        types=slot.types,
        why_hard=why_hard if why_hard.strip() else None,
        refuse_kind=slot.refuse_kind,
        gold=slot.gold,
        review=Review(by=decision.by, decision=DECISIONS[decision.pick], note=decision.note),
    )


def matches_slot(item: Item, slot: Slot) -> bool:
    # "asks" is not compared, because making it needs the table of question types
    texts = {field.label: field.text for field in item.context}
    return set(item.authors.values()) == set(slot.writers) and all(
        texts.get(label) == text for label, text in slot_context(slot).items()
    )


def slot_for(item: Item, slots_by_id: dict[str, Slot]) -> Slot:
    if item.id not in slots_by_id:
        raise ValueError(f"{item.id}: no slot has this id")
    if not matches_slot(item, slots_by_id[item.id]):
        raise ValueError(f"{item.id}: the slots file does not match the folder")
    return slots_by_id[item.id]


def check_slots(slots: list[Slot], items: list[Item]) -> None:
    slots_by_id = {slot.id: slot for slot in slots}
    for item in items:
        slot_for(item, slots_by_id)


def saved_questions(slots: list[Slot], items: list[Item]) -> dict[str, Question | None]:
    slots_by_id = {slot.id: slot for slot in slots}
    questions: dict[str, Question | None] = {}
    for item, decision in [(item, item.decision) for item in items if item.decision is not None]:
        slot = slot_for(item, slots_by_id)
        try:
            questions[item.id] = saved_question(slot, item, decision)
        except ValueError as error:
            raise ValueError(f"{item.id}: {error}") from error
    return questions


def question_files(slots: list[Slot], items: list[Item]) -> dict[str, str]:
    return {
        f"{id_}.yaml": dump_question(question)
        for id_, question in saved_questions(slots, items).items()
        if question is not None
    }


def write_questions(folder: ReviewFolder, slots: list[Slot], items: list[Item]) -> None:
    files = question_files(slots, items)
    target = folder.questions
    new = Path(tempfile.mkdtemp(dir=target.parent, prefix=f"{target.name}.", suffix=".new"))
    old = target.with_name(f"{target.name}.old")
    try:
        for name, text in files.items():
            (new / name).write_text(text, encoding="utf-8")
        shutil.rmtree(old, ignore_errors=True)
        if target.exists():
            target.rename(old)
        new.rename(target)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        if old.exists() and not target.exists():
            old.rename(target)
        raise
    shutil.rmtree(old, ignore_errors=True)
