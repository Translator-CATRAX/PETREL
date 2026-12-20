from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.datavalidation import DataValidation

from petrel.core.review import (
    Item,
    Pick,
    ReviewFolder,
    item_problems,
    items_text,
    open_folder,
    read_items,
    replacing,
    unsaved_picks,
)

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


def folder_report(folder: ReviewFolder) -> tuple[list[str], list[Difference], str]:
    if not folder.jsonl.exists():
        return [f"the JSONL is missing: {folder.jsonl}"], [], ""
    try:
        items = read_items(folder.jsonl)
    except ValueError as error:
        return [str(error)], [], ""
    problems = item_problems(items)
    if not folder.xlsx.exists():
        return [*problems, f"the spreadsheet is missing: {folder.xlsx}"], [], ""
    try:
        rows = read_workbook(folder.xlsx)
    except ValueError as error:
        return [*problems, *str(error).splitlines()], [], ""
    problems += sheet_problems(items, rows)
    found = [] if problems else differences(items, rows)
    decided = sum(item.decision is not None for item in items)
    return problems, found, f"{len(items)} rows, {decided} decided"


def review_report(folder_path: Path) -> tuple[str, list[str], str]:
    try:
        folder = open_folder(folder_path)
    except ValueError as error:
        return folder_path.name, [str(error)], ""
    problems, found, summary = folder_report(folder)
    problems += [difference_line(difference) for difference in found]
    if unsaved := unsaved_picks(folder):
        problems.append(unsaved)
    return folder.name, problems, summary


def check_folder(folder: ReviewFolder) -> None:
    # A review handles its own recovery file, so this check leaves it out
    problems, found, _ = folder_report(folder)
    problems += [difference_line(difference) for difference in found]
    if any(is_decision_column(difference.column) for difference in found):
        problems.append("The decision columns differ, so run bench sync first.")
    if problems:
        raise ValueError("\n".join([f"{folder.name} does not pass bench validate:", *problems]))
