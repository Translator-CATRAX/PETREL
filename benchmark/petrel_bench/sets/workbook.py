import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from zipfile import BadZipFile

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.datavalidation import DataValidation

from petrel_bench.sets.review import (
    Decision,
    Item,
    Opinion,
    PanelReview,
    Pick,
    Recommendation,
    ReviewFolder,
    item_problems,
    items_text,
    open_folder,
    read_items,
    rename_problem,
    replacing,
    unsaved_picks,
)

Version = Literal["jsonl", "sheet"]

DECISION_LABELS = ("decision", "note", "decided by")
PANEL_SEATS = 3
PICKS: tuple[Pick, ...] = ("A", "B", "fix", "drop")
PICK_COLORS = {"A": "BDD7EE", "B": "C6E0B4", "fix": "FFE699", "drop": "F4A6A6"}
RECOMMENDATION_FILL = "EDEDED"
DECISION_FILL = "FCE4D6"
PICK_COLUMNS = ("first pick", "pick", "recommended", "decision")
WORKBOOK_ERRORS = (OSError, KeyError, BadZipFile, InvalidFileException)


def _final_labels(labels: list[str]) -> list[str]:
    return [f"final {label}" for label in labels]


def is_decision_column(column: str) -> bool:
    return column in DECISION_LABELS or column.startswith("final ")


def votes_text(votes: dict[Pick, int]) -> str:
    return ", ".join(f"{pick} {votes[pick]}" for pick in PICKS if votes.get(pick))


def item_row(item: Item) -> dict[str, str]:
    row = {"id": item.id, "kind": item.kind}
    for field in item.context:
        row[field.label] = field.text
    for side in ("A", "B"):
        for field in item.sides[side]:
            row[f"{field.label} {side}"] = field.text
    for seat in range(PANEL_SEATS):
        review = item.panel[seat] if seat < len(item.panel) else None
        number = seat + 1
        row[f"reviewer {number}"] = review.reviewer if review else ""
        row[f"first pick {number}"] = review.first.pick if review else ""
        row[f"pick {number}"] = review.final.pick if review else ""
        row[f"reason {number}"] = review.final.reason if review else ""
    recommendation = item.recommendation
    row["votes"] = votes_text(recommendation.votes) if recommendation else ""
    row["recommended"] = recommendation.pick if recommendation else ""
    row["recommendation reason"] = recommendation.reason if recommendation else ""
    for label in item.editable:
        row[f"recommended {label}"] = (recommendation.fix or {}).get(label, "") if recommendation else ""
    decision = item.decision
    row["decision"] = decision.pick if decision else ""
    for label in item.editable:
        row[f"final {label}"] = (decision.fix or {}).get(label, "") if decision and decision.fix else ""
    row["note"] = decision.note if decision else ""
    row["decided by"] = decision.by if decision else ""
    return row


def _columns(items: list[Item]) -> list[str]:
    return list(dict.fromkeys(column for item in items for column in item_row(item)))


def _width(column: str) -> int:
    if column == "id":
        return 8
    if "question" in column or "reason" in column or "why hard" in column:
        return 48
    if column in ("kind", "votes", "recommended") or column.rstrip("0123456789 ") in ("first pick", "pick"):
        return 12
    if column in ("decision", "decided by", "note") or column.startswith("reviewer"):
        return 16
    return 28


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", start_color=color, end_color=color)


def _fill_for(column: str, text: str) -> PatternFill | None:
    base = column.rstrip("0123456789 ")
    if base in PICK_COLUMNS and text in PICK_COLORS:
        return _fill(PICK_COLORS[text])
    if column.startswith(("recommended", "votes", "recommendation")):
        return _fill(RECOMMENDATION_FILL)
    if is_decision_column(column):
        return _fill(DECISION_FILL)
    return None


def build_workbook(items: list[Item]) -> openpyxl.Workbook:
    columns = _columns(items)
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    top = Alignment(wrap_text=True, vertical="top")
    for number, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=number, value=column)
        cell.data_type = "s"
        cell.font = Font(bold=True)
        cell.alignment = top
        sheet.column_dimensions[get_column_letter(number)].width = _width(column)
    for line, item in enumerate(items, start=2):
        row = item_row(item)
        for number, column in enumerate(columns, start=1):
            text = row.get(column, "")
            cell = sheet.cell(row=line, column=number, value=text)
            # openpyxl would turn text like =1+1 into a formula
            cell.data_type = "s"
            cell.alignment = top
            fill = _fill_for(column, text)
            if fill:
                cell.fill = fill
    sheet.freeze_panes = "B2"
    if items:
        letter = get_column_letter(columns.index("decision") + 1)
        rule = DataValidation(
            type="list", formula1='"A,B,fix,drop"', allow_blank=True, showErrorMessage=True, errorStyle="stop"
        )
        rule.add(f"{letter}2:{letter}{len(items) + 1}")
        sheet.add_data_validation(rule)
    return book


def write_workbook(items: list[Item], path: Path) -> None:
    with replacing(path) as [temporary]:
        build_workbook(items).save(temporary)


def write_pair(items: list[Item], folder: ReviewFolder) -> None:
    # Both files are ready before either is replaced, so a text the spreadsheet refuses changes neither
    with replacing(folder.jsonl, folder.xlsx) as [jsonl, xlsx]:
        jsonl.write_text(items_text(items), encoding="utf-8")
        build_workbook(items).save(xlsx)


def read_workbook(path: Path) -> list[dict[str, str]]:
    try:
        book = openpyxl.load_workbook(path, read_only=True)
        try:
            sheet = book.worksheets[0]
            lines = [
                ["" if value is None else str(value) for value in line]
                for line in sheet.iter_rows(values_only=True)
            ]
        finally:
            book.close()
    except WORKBOOK_ERRORS as error:
        raise ValueError(f"the spreadsheet cannot be read: {error}") from error
    if not lines:
        return []
    headers = lines[0]
    # Each row becomes a dict, which would keep only the last of two columns with one name
    twice = [header for header, count in Counter(headers).items() if header and count > 1]
    if twice:
        raise ValueError("\n".join(f"the spreadsheet has the column {header} twice" for header in twice))
    return [dict(zip(headers, line, strict=False)) for line in lines[1:] if any(line)]


@dataclass(frozen=True)
class Difference:
    id: str
    column: str
    jsonl: str
    sheet: str


def sheet_problems(items: list[Item], rows: list[dict[str, str]]) -> list[str]:
    problems = []
    if rows:
        expected = _columns(items)
        problems += [
            f"the spreadsheet has no column: {column}" for column in expected if column not in rows[0]
        ]
        problems += [
            f"the spreadsheet has a column the JSONL does not: {column}"
            for column in rows[0]
            if column not in expected
        ]
    want = [item.id for item in items]
    have = [row.get("id", "") for row in rows]
    problems += [f"the spreadsheet has no row {id_}" for id_ in want if id_ not in have]
    problems += [f"the spreadsheet has a row the JSONL does not: {id_}" for id_ in have if id_ not in want]
    if not problems and len(have) != len(want):
        problems.append(f"the spreadsheet has {len(have)} rows and the JSONL has {len(want)}")
    elif not problems and have != want:
        first = next(sheet_id for sheet_id, id_ in zip(have, want, strict=True) if sheet_id != id_)
        problems.append(f"the rows are not in the JSONL's order, first at {first}")
    return problems


def differences(items: list[Item], rows: list[dict[str, str]]) -> list[Difference]:
    found = []
    for item, row in zip(items, rows, strict=True):
        for column, text in item_row(item).items():
            if row.get(column, "") != text:
                found.append(Difference(item.id, column, text, row.get(column, "")))
    return found


def difference_line(found: Difference) -> str:
    jsonl, sheet = (text.replace("\n", "\\n") for text in (found.jsonl, found.sheet))
    return f'{found.id}, {found.column}: JSONL has "{jsonl}", the spreadsheet has "{sheet}"'


def decision_cells(row: dict[str, str]) -> dict[str, str]:
    return {column: text for column, text in row.items() if is_decision_column(column) and text}


def row_suggestion(item: Item, row: dict[str, str]) -> Version | None:
    shown = item_row(item)
    jsonl = decision_cells(shown)
    sheet = decision_cells({column: row.get(column, "") for column in shown})
    if jsonl == sheet:
        return "jsonl"
    if bool(jsonl.get("decision")) != bool(sheet.get("decision")):
        return "jsonl" if jsonl.get("decision") else "sheet"
    if jsonl.get("decision") != sheet.get("decision"):
        return None
    # A side is fuller only when it also has every filled cell of the other side with the same text
    if jsonl.items() <= sheet.items():
        return "sheet"
    if sheet.items() <= jsonl.items():
        return "jsonl"
    return None


def sheet_pick(item_id: str, column: str, text: str) -> Pick:
    pick = next((choice for choice in PICKS if choice == text), None)
    if pick is None:
        raise ValueError(f'{item_id}, {column}: the pick must be A, B, fix or drop, not "{text}"')
    return pick


def sheet_votes(item_id: str, text: str) -> dict[Pick, int]:
    votes: dict[Pick, int] = {}
    for part in text.split(", ") if text else []:
        pick, _, count = part.partition(" ")
        if not re.fullmatch("[0-9]+", count):
            raise ValueError(f'{item_id}, votes: write the votes like "A 2, fix 1", not "{text}"')
        votes[sheet_pick(item_id, "votes", pick)] = int(count)
    return votes


def check_fixed_cells(item_id: str, prefix: str, what: str, pick: Pick, fix: dict[str, str] | None) -> None:
    # The rules of fix_problems, told by the column, so the person knows which cell to change
    if fix is None:
        return
    if pick != "fix":
        label = next(label for label, text in fix.items() if text)
        raise ValueError(f"{item_id}, {prefix} {label}: the {what} is {pick} but has fixed text")
    if "question" in fix and not fix["question"].strip():
        raise ValueError(f"{item_id}, {prefix} question: the fixed 'question' is empty")


def stripped(fields: dict[str, str]) -> dict[str, str]:
    return {label: text.strip() for label, text in fields.items()}


def sheet_decision(item: Item, row: dict[str, str], at: str) -> Decision | None:
    text = row.get("decision", "")
    if not text:
        # The rewritten spreadsheet would lose a note, a name or a fixed text that has no decision to hold it
        if any(cell for column, cell in row.items() if is_decision_column(column)):
            raise ValueError(
                f"{item.id}, decision: the decision is empty but the note, name or fixed text is filled"
            )
        return None
    pick = sheet_pick(item.id, "decision", text)
    by = row.get("decided by", "")
    if not by.strip():
        raise ValueError(f"{item.id}, decided by: the decision has no name")
    finals = {label: row.get(f"final {label}", "") for label in item.editable}
    fix = finals if pick == "fix" or any(finals.values()) else None
    check_fixed_cells(item.id, "final", "decision", pick, fix)
    decision = Decision(by=by, pick=pick, fix=fix, note=row.get("note", ""), at=at)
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


def sheet_opinion(item_id: str, column: str, text: str, reason: str, old: Opinion | None) -> Opinion:
    pick = sheet_pick(item_id, column, text)
    # The sheet shows no fixed text of a reviewer, so a fix keeps the text it had
    fix = old.fix if old is not None and pick == "fix" else None
    if pick == "fix" and fix is None:
        raise ValueError(
            f"{item_id}, {column}: a reviewer's fix needs its fixed text, which the sheet does not show"
        )
    return Opinion(pick=pick, reason=reason, fix=fix)


def sheet_panel(item: Item, row: dict[str, str]) -> list[PanelReview]:
    panel = []
    for seat in range(PANEL_SEATS):
        number = seat + 1
        reviewer, first, final, reason = (
            row.get(f"{column} {number}", "") for column in ("reviewer", "first pick", "pick", "reason")
        )
        if not (reviewer or first or final or reason):
            continue
        old = item.panel[seat] if seat < len(item.panel) else None
        old_first, old_final = (old.first, old.final) if old is not None else (None, None)
        # The sheet does not show the first-round reason, so it stays
        first_reason = old_first.reason if old_first is not None else ""
        panel.append(
            PanelReview(
                reviewer=reviewer,
                first=sheet_opinion(item.id, f"first pick {number}", first, first_reason, old_first),
                final=sheet_opinion(item.id, f"pick {number}", final, reason, old_final),
            )
        )
    return panel


def sheet_recommendation(item: Item, row: dict[str, str]) -> Recommendation | None:
    old = item.recommendation
    votes_cell, pick_cell, reason = (
        row.get(column, "") for column in ("votes", "recommended", "recommendation reason")
    )
    fix_cells = {label: row.get(f"recommended {label}", "") for label in item.editable}
    if not (votes_cell or pick_cell or reason or any(fix_cells.values())):
        return None
    pick = sheet_pick(item.id, "recommended", pick_cell)
    fix = fix_cells if pick == "fix" or any(fix_cells.values()) else None
    check_fixed_cells(item.id, "recommended", "recommendation", pick, fix)
    # The sheet leaves out votes of 0, so votes it shows unchanged keep them
    if old is not None and votes_text(old.votes) == votes_cell:
        votes = old.votes
    else:
        votes = sheet_votes(item.id, votes_cell)
    return Recommendation(
        by=old.by if old is not None else "",
        votes=votes,
        pick=pick,
        reason=reason,
        fix=fix,
    )


def apply_row(item: Item, row: dict[str, str], at: str) -> Item:
    same_decision = all(
        row.get(column, "") == text for column, text in item_row(item).items() if is_decision_column(column)
    )
    applied = item.model_copy(
        update={
            "context": [
                field.model_copy(update={"text": row.get(field.label, "")}) for field in item.context
            ],
            "sides": {
                side: [
                    field.model_copy(update={"text": row.get(f"{field.label} {side}", "")})
                    for field in fields
                ]
                for side, fields in item.sides.items()
            },
            "panel": sheet_panel(item, row),
            "recommendation": sheet_recommendation(item, row),
            # A decision the sheet shows unchanged keeps its time and where its fixed text came from
            "decision": item.decision if same_decision else sheet_decision(item, row, at),
        }
    )
    decision = applied.decision
    # The question file names the chair as the writer of a fix from the chair
    if decision is not None and decision.fix_source == "chair" and applied.recommendation is None:
        raise ValueError(
            f"{item.id}, recommended: the decision keeps the chair's fixed text, "
            "so the recommendation must stay"
        )
    problems = item_problems([applied])
    if problems:
        raise ValueError("\n".join(problems))
    return applied


def folder_report(folder: ReviewFolder) -> tuple[list[str], list[Item], list[dict[str, str]]]:
    if not folder.jsonl.exists():
        return [rename_problem(folder) or f"the JSONL is missing: {folder.jsonl}"], [], []
    try:
        items = read_items(folder.jsonl)
    except ValueError as error:
        return [str(error)], [], []
    problems = item_problems(items)
    if not folder.xlsx.exists():
        # prepare writes the spreadsheet at its end, and a rerun writes a missing one
        missing = f"the spreadsheet is missing: {folder.xlsx}"
        return [*problems, f"{missing}, run petrel bench prepare on the set again to finish it"], items, []
    try:
        rows = read_workbook(folder.xlsx)
    except ValueError as error:
        return [*problems, *str(error).splitlines()], items, []
    return [*problems, *sheet_problems(items, rows)], items, rows


def rows_summary(items: list[Item]) -> str:
    decided = sum(item.decision is not None for item in items)
    return f"{len(items)} rows, {decided} decided"


def review_report(folder_path: Path) -> tuple[str, list[str], str]:
    try:
        folder = open_folder(folder_path)
    except ValueError as error:
        return folder_path.name, [str(error)], ""
    problems, items, rows = folder_report(folder)
    if not problems:
        problems = [difference_line(difference) for difference in differences(items, rows)]
    if unsaved := unsaved_picks(folder):
        problems.append(unsaved)
    return folder.name, problems, rows_summary(items)


def check_folder(folder: ReviewFolder) -> None:
    # A review handles its own recovery file, so this check leaves it out
    problems, items, rows = folder_report(folder)
    if not problems and (found := differences(items, rows)):
        problems = [
            *(difference_line(difference) for difference in found),
            "Run petrel bench validate to keep the JSONL or the Sheet version of each row.",
        ]
    if problems:
        raise ValueError("\n".join([f"{folder.name} does not pass bench validate:", *problems]))
