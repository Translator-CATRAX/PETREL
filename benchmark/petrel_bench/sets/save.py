import shutil
import tempfile
from pathlib import Path
from typing import Literal

from petrel_bench.questions.question import Question, Review, dump_question
from petrel_bench.sets.drafts import Slot
from petrel_bench.sets.panel import SIDES, slot_context
from petrel_bench.sets.review import Decision, Item, Pick, ReviewFolder, Side

DECISIONS: dict[Pick, Literal["kept", "fixed", "dropped"]] = {
    "A": "kept",
    "B": "kept",
    "fix": "fixed",
    "drop": "dropped",
}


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


def text_problem(slot: Slot, fields: dict[str, str], source: str) -> str | None:
    if not fields.get("question", "").strip():
        return f"the 'question' of {source} is empty"
    if slot.kind == "answer" and not fields.get("why hard", "").strip():
        return f"the 'why hard' of {source} is empty"
    return None


def saved_question(slot: Slot, item: Item, decision: Decision) -> Question | None:
    if decision.pick == "fix":
        fields, source, writer = decision.fix or {}, "the fix", fix_writer(item, decision)
    else:
        if decision.pick == "drop":
            # A dropped question keeps a draft's text as a record, and an empty draft never stops a drop
            side = next(
                (side for side in SIDES if text_problem(slot, side_fields(item, side), side) is None), None
            )
            if side is None:
                return None
        else:
            side = decision.pick
        fields, source, writer = side_fields(item, side), side, item.authors[side]
    if problem := text_problem(slot, fields, source):
        raise ValueError(problem)
    question, why_hard = fields["question"], fields.get("why hard", "")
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
        raise ValueError(f"{item.id}: no question plan has this id")
    if not matches_slot(item, slots_by_id[item.id]):
        raise ValueError(f"{item.id}: the row does not match its question plan in question-plans.jsonl")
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
