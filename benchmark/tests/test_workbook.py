import openpyxl
import pytest
from openpyxl.utils.exceptions import IllegalCharacterError

from petrel_bench.sets.review import (
    Decision,
    Field,
    Item,
    Opinion,
    PanelReview,
    Recommendation,
    open_folder,
    read_items,
)
from petrel_bench.sets.workbook import (
    DECISION_LABELS,
    PICK_COLORS,
    Difference,
    apply_row,
    differences,
    item_row,
    read_workbook,
    review_report,
    row_suggestion,
    sheet_problems,
    write_pair,
    write_workbook,
)


def make_item(id_: str = "x001", **changes: object) -> Item:
    fields: dict[str, object] = {
        "id": id_,
        "kind": "question_pair",
        "context": [Field(label="topic", text="asthma")],
        "sides": {
            "A": [Field(label="question", text="What treats asthma?"), Field(label="why hard", text="x")],
            "B": [
                Field(label="question", text="Which drugs help asthma?"),
                Field(label="why hard", text="y"),
            ],
        },
        "editable": ["question", "why hard"],
        "authors": {"A": "writer-one", "B": "writer-two"},
    }
    return Item.model_validate(fields | changes)


def opinion(pick: str, reason: str = "") -> Opinion:
    return Opinion.model_validate({"pick": pick, "reason": reason})


FULL = make_item(
    panel=[
        PanelReview(reviewer="seat-one", first=opinion("A", "short"), final=opinion("B", "clearer")),
        PanelReview(reviewer="seat-two", first=opinion("B"), final=opinion("B", "same")),
    ],
    recommendation=Recommendation.model_validate(
        {
            "by": "chair",
            "votes": {"A": 1, "B": 2, "fix": 0, "drop": 0},
            "pick": "fix",
            "reason": "merge them",
            "fix": {"question": "Which drugs treat asthma?", "why hard": "z"},
        }
    ),
    decision=Decision.model_validate(
        {
            "by": "sam",
            "pick": "fix",
            "fix": {"question": "Final?", "why hard": "w"},
            "note": "ok",
            "at": "2026-12-19T10:00:00Z",
        }
    ),
)


def test_item_row_columns_and_values():
    row = item_row(FULL)
    assert list(row) == [
        "id", "kind", "topic",
        "question A", "why hard A", "question B", "why hard B",
        "reviewer 1", "first pick 1", "pick 1", "reason 1",
        "reviewer 2", "first pick 2", "pick 2", "reason 2",
        "reviewer 3", "first pick 3", "pick 3", "reason 3",
        "votes", "recommended", "recommendation reason",
        "recommended question", "recommended why hard",
        "decision", "final question", "final why hard", "note", "decided by",
    ]  # fmt: skip
    assert row["reviewer 2"] == "seat-two"
    assert (row["first pick 1"], row["pick 1"], row["reason 1"]) == ("A", "B", "clearer")
    assert row["reviewer 3"] == ""
    assert row["votes"] == "A 1, B 2"
    assert row["recommended"] == "fix"
    assert row["recommended question"] == "Which drugs treat asthma?"
    assert row["decision"] == "fix"
    assert row["final question"] == "Final?"
    assert (row["note"], row["decided by"]) == ("ok", "sam")


def test_item_row_of_an_undecided_item_is_empty_there():
    row = item_row(make_item())
    assert [row[column] for column in ("votes", "recommended", "decision", "final question", "note")] == [
        ""
    ] * 5


def test_decision_labels():
    assert DECISION_LABELS == ("decision", "note", "decided by")


def test_pick_colors():
    assert set(PICK_COLORS) == {"A", "B", "fix", "drop"}
    assert len(set(PICK_COLORS.values())) == 4


def test_workbook_is_formatted(tmp_path):
    write_workbook([FULL, make_item("x002")], tmp_path / "x.xlsx")
    sheet = openpyxl.load_workbook(tmp_path / "x.xlsx").active
    headers = [cell.value for cell in sheet[1]]
    decision_column = openpyxl.utils.get_column_letter(headers.index("decision") + 1)
    assert all(cell.font.bold for cell in sheet[1])
    assert sheet.freeze_panes == "B2"
    assert sheet["F2"].alignment.wrap_text and sheet["F2"].alignment.vertical == "top"
    assert [str(rule.sqref) for rule in sheet.data_validations.dataValidation] == [
        f"{decision_column}2:{decision_column}3"
    ]
    rule = sheet.data_validations.dataValidation[0]
    assert (rule.formula1, rule.showErrorMessage, rule.errorStyle) == ('"A,B,fix,drop"', True, "stop")
    assert sheet[f"{decision_column}2"].fill.fgColor.rgb.endswith(PICK_COLORS["fix"])
    assert sheet.column_dimensions["A"].width < sheet.column_dimensions["D"].width


@pytest.mark.parametrize("text", ["=1+1", "+44", "-x", "@here", "line one\nline two", "“quoted” − А"])
def test_workbook_keeps_text(tmp_path, text):
    item = make_item(context=[Field(label="topic", text=text)])
    write_workbook([item], tmp_path / "x.xlsx")
    sheet = openpyxl.load_workbook(tmp_path / "x.xlsx").active
    assert sheet["C2"].data_type == "s"
    assert read_workbook(tmp_path / "x.xlsx")[0]["topic"] == text


def test_write_workbook_leaves_no_temporary_file(tmp_path):
    write_workbook([FULL], tmp_path / "x.xlsx")
    assert [path.name for path in tmp_path.iterdir()] == ["x.xlsx"]


def test_write_pair_replaces_neither_file_when_one_cannot_be_written(tmp_path):
    (tmp_path / "pilot").mkdir()
    folder = open_folder(tmp_path / "pilot")
    write_pair([FULL], folder)
    assert read_items(folder.jsonl) == [FULL]
    assert read_workbook(folder.xlsx)[0]["final question"] == "Final?"
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    with pytest.raises(IllegalCharacterError):
        write_pair([make_item(context=[Field(label="topic", text="pasted\x0bnote")])], folder)
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before
    assert sorted(path.name for path in folder.path.iterdir()) == ["pilot.jsonl", "pilot.xlsx"]


def test_validate_names_a_column_the_spreadsheet_has_twice(tmp_path):
    (tmp_path / "pilot").mkdir()
    folder = open_folder(tmp_path / "pilot")
    write_pair([make_item()], folder)
    book = openpyxl.load_workbook(folder.xlsx)
    sheet = book.active
    end = sheet.max_column
    sheet.cell(row=1, column=end + 1, value="decision")
    sheet.cell(row=1, column=end + 2, value="decided by")
    sheet.cell(row=2, column=end + 5, value="typed far to the right")
    book.save(folder.xlsx)
    assert review_report(folder.path)[1] == [
        "the spreadsheet has the column decision twice",
        "the spreadsheet has the column decided by twice",
    ]


def test_read_workbook_reads_empty_cells_as_empty_text(tmp_path):
    write_workbook([make_item()], tmp_path / "x.xlsx")
    assert read_workbook(tmp_path / "x.xlsx")[0]["decision"] == ""


ITEMS = [make_item("x001"), make_item("x002")]


def rows_of(items: list[Item]) -> list[dict[str, str]]:
    return [item_row(item) for item in items]


def without_note(rows):
    return [{k: v for k, v in row.items() if k != "note"} for row in rows]


def with_extra(rows):
    return [row | {"extra": ""} for row in rows]


@pytest.mark.parametrize(
    ("rows", "problem"),
    [
        (without_note(rows_of(ITEMS)), "the spreadsheet has no column: note"),
        (with_extra(rows_of(ITEMS)), "the spreadsheet has a column the JSONL does not: extra"),
        (rows_of(ITEMS[:1]), "the spreadsheet has no row x002"),
        (rows_of([*ITEMS, make_item("x009")]), "the spreadsheet has a row the JSONL does not: x009"),
        (rows_of(ITEMS[::-1]), "the rows are not in the JSONL's order, first at x002"),
    ],
)
def test_sheet_problems(rows, problem):
    assert sheet_problems(ITEMS, rows) == [problem]


def test_sheet_problems_empty_when_they_match():
    assert sheet_problems(ITEMS, rows_of(ITEMS)) == []


def test_differences():
    rows = rows_of(ITEMS)
    rows[0]["decision"] = "B"
    assert differences(ITEMS, rows) == [Difference("x001", "decision", "", "B")]


T = "2026-12-19T10:00:00Z"
AT = "2026-12-20T09:00:00Z"


def decided_item(**fields: object) -> Item:
    return make_item(decision=Decision.model_validate({"by": "sam", "at": T} | fields))


FIX_WITH_NOTE = decided_item(pick="fix", fix={"question": "Q?", "why hard": ""}, note="checked")
FIX_WITH_WHY = decided_item(pick="fix", fix={"question": "Q?", "why hard": "w"})


@pytest.mark.parametrize(
    ("jsonl", "sheet", "suggestion"),
    [
        pytest.param(make_item(), item_row(decided_item(pick="B")), "sheet", id="only the sheet decided"),
        pytest.param(decided_item(pick="B"), item_row(make_item()), "jsonl", id="only the JSONL decided"),
        pytest.param(
            decided_item(pick="B"),
            item_row(decided_item(pick="B", note="checked")),
            "sheet",
            id="sheet fuller",
        ),
        pytest.param(
            decided_item(pick="B", note="checked"),
            item_row(decided_item(pick="B")),
            "jsonl",
            id="JSONL fuller",
        ),
        pytest.param(decided_item(pick="A"), item_row(decided_item(pick="B")), None, id="two decisions"),
        pytest.param(FIX_WITH_NOTE, item_row(FIX_WITH_WHY), None, id="each has a cell the other lacks"),
        pytest.param(
            make_item(),
            item_row(make_item()) | {"question A": "What cures asthma?"},
            "jsonl",
            id="model text",
        ),
    ],
)
def test_row_suggestion(jsonl, sheet, suggestion):
    assert row_suggestion(jsonl, sheet) == suggestion


def test_apply_row_takes_model_text_from_the_sheet():
    row = item_row(FULL) | {
        "topic": "asthma in adults",
        "question B": "Which drugs help adults with asthma?",
        "reviewer 1": "seat-three",
        "pick 1": "A",
        "reason 1": "shorter",
        "votes": "A 2, B 1",
        "recommended": "B",
        "recommendation reason": "B reads better",
        "recommended question": "",
        "recommended why hard": "",
    }
    assert apply_row(FULL, row, AT) == FULL.model_copy(
        update={
            "context": [Field(label="topic", text="asthma in adults")],
            "sides": {
                "A": FULL.sides["A"],
                "B": [
                    Field(label="question", text="Which drugs help adults with asthma?"),
                    Field(label="why hard", text="y"),
                ],
            },
            "panel": [
                PanelReview(
                    reviewer="seat-three", first=opinion("A", "short"), final=opinion("A", "shorter")
                ),
                FULL.panel[1],
            ],
            "recommendation": Recommendation.model_validate(
                {"by": "chair", "votes": {"A": 2, "B": 1}, "pick": "B", "reason": "B reads better"}
            ),
        }
    )


UNDECIDED = FULL.model_copy(update={"decision": None})


@pytest.mark.parametrize(
    ("item", "cells", "decision"),
    [
        (UNDECIDED, {"decision": "B", "decided by": "ana"}, {"by": "ana", "pick": "B"}),
        (
            UNDECIDED,
            {"decision": "fix", "final question": "Which drugs treat asthma?", "final why hard": "z"}
            | {"decided by": "ana"},
            {
                "by": "ana",
                "pick": "fix",
                "fix": {"question": "Which drugs treat asthma?", "why hard": "z"},
                "fix_source": "chair",
            },
        ),
        (
            UNDECIDED,
            {"decision": "fix", "final question": " Which drugs treat asthma?\n", "final why hard": "z "}
            | {"decided by": "ana"},
            {
                "by": "ana",
                "pick": "fix",
                "fix": {"question": " Which drugs treat asthma?\n", "why hard": "z "},
                "fix_source": "chair",
            },
        ),
        (
            UNDECIDED,
            {"decision": "fix", "final question": "My question?", "final why hard": "mine"}
            | {"decided by": "ana"},
            {
                "by": "ana",
                "pick": "fix",
                "fix": {"question": "My question?", "why hard": "mine"},
                "fix_source": "own",
            },
        ),
        (
            FULL,
            {"note": "checked again"},
            {
                "by": "sam",
                "pick": "fix",
                "fix": {"question": "Final?", "why hard": "w"},
                "note": "checked again",
            },
        ),
    ],
)
def test_apply_row_takes_the_decision_from_the_sheet(item, cells, decision):
    applied = apply_row(item, item_row(item) | cells, AT)
    assert applied.decision == Decision.model_validate({"at": AT} | decision)
    assert applied.model_copy(update={"decision": None}) == UNDECIDED


CHAIR_DECIDED = FULL.model_copy(update={"decision": FULL.decision.model_copy(update={"fix_source": "chair"})})
NO_RECOMMENDATION = dict.fromkeys(
    ("votes", "recommended", "recommendation reason", "recommended question", "recommended why hard"), ""
)


@pytest.mark.parametrize(
    ("item", "cells", "problem"),
    [
        (FULL, {"recommended question": ""}, "x001, recommended question: the fixed 'question' is empty"),
        (
            FULL,
            {"recommended": "B"},
            "x001, recommended question: the recommendation is B but has fixed text",
        ),
        (
            FULL,
            {"pick 2": "fix"},
            "x001, pick 2: a reviewer's fix needs its fixed text, which the sheet does not show",
        ),
        (FULL, {"decided by": ""}, "x001, decided by: the decision has no name"),
        (FULL, {"decision": "B"}, "x001, final question: the decision is B but has fixed text"),
        (FULL, {"final question": " "}, "x001, final question: the fixed 'question' is empty"),
        (
            FULL,
            {"decision": ""},
            "x001, decision: the decision is empty but the note, name or fixed text is filled",
        ),
        (FULL, {"decision": "keep"}, 'x001, decision: the pick must be A, B, fix or drop, not "keep"'),
        (FULL, {"votes": "B one"}, 'x001, votes: write the votes like "A 2, fix 1", not "B one"'),
        (
            CHAIR_DECIDED,
            NO_RECOMMENDATION,
            "x001, recommended: the decision keeps the chair's fixed text, so the recommendation must stay",
        ),
    ],
)
def test_apply_row_names_the_column(item, cells, problem):
    with pytest.raises(ValueError) as error:
        apply_row(item, item_row(item) | cells, AT)
    assert str(error.value) == problem
