import csv
import io

from petrel.core.drafts import Slot
from petrel.core.question import Question, Review

COLUMNS = [
    "id",
    "kind",
    "topic",
    "asks",
    "example answers",
    "question A",
    "why hard A",
    "question B",
    "why hard B",
    "flags",
    "decision",
    "final question",
    "final why hard",
    "note",
]
# A sheet reads a cell that starts with = + - or @ as a formula, and hides a leading ' as a sign for text
QUOTED_STARTS = ("=", "+", "-", "@", "'")
DECISIONS = {"a": "kept", "b": "kept", "fix": "fixed", "drop": "dropped"}


def quote_cell(text: str) -> str:
    return f"'{text}" if text.startswith(QUOTED_STARTS) else text


def unquote_cell(cell: str) -> str:
    return cell[1:] if cell.startswith("'") and cell[1:].startswith(QUOTED_STARTS) else cell


def write_sheet(rows: list[dict[str, str]]) -> str:
    text = io.StringIO()
    writer = csv.DictWriter(text, COLUMNS)
    writer.writeheader()
    writer.writerows({column: quote_cell(row[column]) for column in COLUMNS} for row in rows)
    return text.getvalue()


def read_sheet(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text), restval="")
    missing = [column for column in COLUMNS if column not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"the sheet has no column: {', '.join(missing)}")
    return [{column: unquote_cell(row[column]) for column in COLUMNS} for row in reader]


def review_question(slot: Slot, row: dict[str, str], by: str) -> Question | None:
    decision = row["decision"].strip().lower()
    if decision not in DECISIONS:
        raise ValueError(f'the decision must be A, B, fix or drop, not "{row["decision"]}"')
    source = decision
    if decision == "drop":
        if row["question A"].strip():
            source = "a"
        elif row["question B"].strip():
            source = "b"
        else:
            return None
    first, second = slot.writers
    question_column, why_hard_column, writer = {
        "a": ("question A", "why hard A", first),
        "b": ("question B", "why hard B", second),
        "fix": ("final question", "final why hard", f"{first} + {second}"),
    }[source]
    if not row[question_column].strip():
        raise ValueError(f'"{question_column}" is empty')
    why_hard = row[why_hard_column]
    if slot.kind == "answer" and not why_hard.strip():
        raise ValueError(f'"{why_hard_column}" is empty')
    return Question(
        id=slot.id,
        writer=writer,
        split=slot.split,
        question=row[question_column],
        kind=slot.kind,
        hops=len(slot.gold.edges) if slot.gold else None,
        types=slot.types,
        why_hard=why_hard if why_hard.strip() else None,
        refuse_kind=slot.refuse_kind,
        gold=slot.gold,
        review=Review(by=by, decision=DECISIONS[decision], note=row["note"]),
    )


def reviewed_questions(slots: list[Slot], rows: list[dict[str, str]], by: str) -> dict[str, Question | None]:
    slots_by_id = {slot.id: slot for slot in slots}
    questions: dict[str, Question | None] = {}
    for number, row in enumerate(rows, start=2):
        try:
            if row["id"] in questions:
                raise ValueError("an earlier row has the same id")
            if row["id"] not in slots_by_id:
                raise ValueError("no slot has this id")
            questions[row["id"]] = review_question(slots_by_id[row["id"]], row, by)
        except ValueError as error:
            raise ValueError(f"row {number} ({row['id']}): {error}") from error
    return questions
