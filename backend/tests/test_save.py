import io
import json
import re
from pathlib import Path

import openpyxl
import pytest
from rich.console import Console

from petrel.core.drafts import Slot
from petrel.core.question import Question, Review
from petrel.core.review import Decision, Field, Item, Recommendation, open_folder, read_items, write_items
from petrel.core.save import question_files, saved_questions, write_questions
from petrel.core.workbook import review_report, write_workbook
from petrel.screen import run_sync

DATA = Path(__file__).parent / "data" / "review"
SLOTS = [Slot.model_validate(json.loads(line)) for line in (DATA / "slots.jsonl").read_text().splitlines()]
T = "2026-12-19T10:00:00Z"
F = {"question": "fixed\nquestion ", "why hard": "why fixed"}
CHAIR_FIX = {"question": "chair question", "why hard": "chair why"}
TEXTS = {
    "question A": "question from A",
    "why hard A": "why A",
    "question B": "question from B",
    "why hard B": "why B",
}
REFUSE_AUTHORS = ("claude-opus-5-5", "gpt-6.2-sol")
AUTHORS = {"d003": REFUSE_AUTHORS}
CONTEXTS = {
    "d001": {
        "topic": "postherpetic neuralgia (MONDO:0041052)",
        "asks": "what treats it?",
        "hard with": "Never name the disease.",
        "example answers": "gabapentin\npregabalin\nlidocaine",
    },
    "d002": {
        "topic": "amyotrophic lateral sclerosis (MONDO:0004976)",
        "asks": "which genes, then which chemicals?",
        "hard with": "Use an abbreviation.",
        "example answers": "zinc\ncopper\nebselen",
    },
    "d003": {
        "topic": "ibuprofen (CHEBI:5855)",
        "asks": "a dose",
        "hard with": "Give a body weight.",
        "example answers": "",
    },
}


def make_item(id_, decision, texts=None, authors=None, context=None):
    cells = TEXTS | (texts or {})
    authors = authors or AUTHORS.get(id_, ("claude-fable-5-2", "gpt-6.3-astra"))
    context = CONTEXTS.get(id_, {}) | (context or {})
    return Item(
        id=id_,
        kind="question_pair",
        context=[Field(label=label, text=text) for label, text in context.items()],
        sides={
            side: [Field(label=label, text=cells[f"{label} {side}"]) for label in ("question", "why hard")]
            for side in ("A", "B")
        },
        editable=["question", "why hard"],
        authors=dict(zip(("A", "B"), authors, strict=True)),
        recommendation=Recommendation(
            by="claude-opus-5-5", votes={"fix": 3}, pick="fix", reason="merge them", fix=CHAIR_FIX
        ),
        decision=decision,
    )


def test_saved_questions():
    items = [
        make_item("d001", Decision(by="example", pick="A", at=T)),
        make_item("d002", Decision(by="example", pick="fix", fix=F, fix_source="own", at=T)),
        make_item(
            "d003",
            Decision(by="example", pick="B", note="the other one is too long", at=T),
            authors=REFUSE_AUTHORS,
        ),
    ]
    assert saved_questions(SLOTS, items) == {
        "d001": Question(
            id="d001",
            writer="claude-fable-5-2",
            split="dev",
            question="question from A",
            kind="answer",
            hops=1,
            types=["treats_disease"],
            why_hard="why A",
            gold=SLOTS[0].gold,
            review=Review(by="example", decision="kept"),
        ),
        "d002": Question(
            id="d002",
            writer="example",
            split="dev",
            question="fixed\nquestion ",
            kind="answer",
            hops=2,
            types=["disease_genes", "binds_protein"],
            why_hard="why fixed",
            gold=SLOTS[1].gold,
            review=Review(by="example", decision="fixed"),
        ),
        "d003": Question(
            id="d003",
            writer="gpt-6.2-sol",
            split="dev",
            question="question from B",
            kind="refuse",
            why_hard="why B",
            refuse_kind="dose",
            review=Review(by="example", decision="kept", note="the other one is too long"),
        ),
    }


@pytest.mark.parametrize(
    ("texts", "writer", "question", "why_hard"),
    [
        ({}, "claude-opus-5-5", "question from A", "why A"),
        ({"question A": " ", "why hard A": ""}, "gpt-6.2-sol", "question from B", "why B"),
        ({"why hard A": "  "}, "claude-opus-5-5", "question from A", None),
    ],
)
def test_dropped_question(texts, writer, question, why_hard):
    item = make_item("d003", Decision(by="example", pick="drop", at=T), texts, REFUSE_AUTHORS)
    [dropped] = saved_questions(SLOTS, [item]).values()
    assert (dropped.writer, dropped.question, dropped.why_hard) == (writer, question, why_hard)
    assert dropped.review == Review(by="example", decision="dropped")


@pytest.mark.parametrize(
    ("decision", "writer"),
    [
        (Decision(by="Sam", pick="A", at=T), "claude-fable-5-2"),
        (Decision(by="Sam", pick="fix", fix=F, fix_source="chair", at=T), "claude-opus-5-5"),
        (
            Decision(by="Sam", pick="fix", fix=F, fix_source="chair", edited=True, at=T),
            "claude-opus-5-5 edited by Sam",
        ),
        (Decision(by="Sam", pick="fix", fix=F, fix_source="own", at=T), "Sam"),
        (Decision(by="Sam", pick="fix", fix=F, fix_source="B", at=T), "gpt-6.3-astra"),
    ],
)
def test_writer_names_whose_text_was_kept(decision, writer):
    assert saved_questions(SLOTS, [make_item("d001", decision)])["d001"].writer == writer


def test_question_files_cover_decided_rows_only():
    items = [
        make_item("d001", Decision(by="example", pick="A", at=T)),
        make_item("d002", None),
    ]
    files = question_files(SLOTS, items)
    assert list(files) == ["d001.yaml"]
    assert files["d001.yaml"].startswith("id: d001\nwriter: claude-fable-5-2\nsplit: dev\n")


def test_a_dropped_row_with_both_drafts_skipped_has_no_file():
    skipped = {"question A": "", "why hard A": "", "question B": "", "why hard B": ""}
    items = [make_item("d001", Decision(by="example", pick="drop", at=T), skipped)]
    assert question_files(SLOTS, items) == {}


def test_write_questions_replaces_the_folder(tmp_path):
    folder = open_folder(tmp_path)
    folder.questions.mkdir()
    (folder.questions / "stray.yaml").write_text("id: stray\n")
    (folder.questions / "d002.yaml").write_text("old\n")
    first = [
        make_item("d001", Decision(by="example", pick="A", at=T)),
        make_item("d002", Decision(by="example", pick="B", at=T)),
    ]
    write_questions(folder, SLOTS, first)
    assert sorted(path.name for path in folder.questions.iterdir()) == ["d001.yaml", "d002.yaml"]
    assert "question: question from B\n" in (folder.questions / "d002.yaml").read_text()
    second = [
        make_item("d001", Decision(by="example", pick="B", at=T)),
        make_item("d002", None),
    ]
    write_questions(folder, SLOTS, second)
    assert sorted(path.name for path in folder.questions.iterdir()) == ["d001.yaml"]
    assert "question: question from B\n" in (folder.questions / "d001.yaml").read_text()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["questions"]


def test_write_questions_with_no_decisions_leaves_an_empty_folder(tmp_path):
    folder = open_folder(tmp_path)
    write_questions(folder, SLOTS, [make_item("d001", None)])
    assert list(folder.questions.iterdir()) == []


def test_write_questions_keeps_the_old_folder_when_a_row_is_wrong(tmp_path):
    folder = open_folder(tmp_path)
    folder.questions.mkdir()
    (folder.questions / "d001.yaml").write_text("kept\n")
    with pytest.raises(ValueError, match="d009: no slot has this id"):
        write_questions(folder, SLOTS, [make_item("d009", Decision(by="e", pick="A", at=T))])
    assert [path.read_text() for path in folder.questions.iterdir()] == ["kept\n"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["questions"]


@pytest.mark.parametrize(
    ("id_", "decision", "texts", "message"),
    [
        (
            "d001",
            Decision(by="e", pick="fix", fix={"question": " ", "why hard": "why"}, fix_source="own", at=T),
            {},
            "d001: the 'question' of the fix is empty",
        ),
        (
            "d001",
            Decision(by="e", pick="fix", fix={"question": "fixed", "why hard": ""}, fix_source="own", at=T),
            {},
            "d001: the 'why hard' of the fix is empty",
        ),
        ("d002", Decision(by="e", pick="B", at=T), {"why hard B": " "}, "d002: the 'why hard' of B is empty"),
        ("d003", Decision(by="e", pick="A", at=T), {"question A": ""}, "d003: the 'question' of A is empty"),
        ("d009", Decision(by="e", pick="A", at=T), {}, "d009: no slot has this id"),
        (
            "d001",
            Decision(by="e", pick="fix", fix=F, at=T),
            {},
            "d001: cannot tell who wrote the fixed text",
        ),
    ],
)
def test_save_names_the_item(id_, decision, texts, message):
    with pytest.raises(ValueError) as error:
        saved_questions(SLOTS, [make_item(id_, decision, texts)])
    assert str(error.value) == message


@pytest.mark.parametrize(
    ("authors", "context"),
    [
        (REFUSE_AUTHORS, {}),
        (None, {"topic": "shingles pain (MONDO:0041052)"}),
        (None, {"hard with": "Name the disease."}),
        (None, {"example answers": "gabapentin"}),
    ],
    ids=["authors", "topic", "hard with", "example answers"],
)
def test_save_needs_the_slots_the_folder_was_made_from(authors, context):
    item = make_item("d001", Decision(by="e", pick="A", at=T), authors=authors, context=context)
    with pytest.raises(ValueError) as error:
        saved_questions(SLOTS, [item])
    assert str(error.value) == "d001: the slots file does not match the folder"


FROM_A = Decision(
    by="Sam",
    pick="fix",
    fix={"question": "question from A", "why hard": "why A"},
    fix_source="A",
    edited=True,
    at=T,
)


def make_folder(tmp_path):
    path = tmp_path / "pilot-10-dev"
    path.mkdir()
    folder = open_folder(path)
    items = [make_item("d001", None), make_item("d002", FROM_A)]
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    return folder


def edit_sheet(folder, changes):
    book = openpyxl.load_workbook(folder.xlsx)
    sheet = book.active
    headers = [cell.value for cell in sheet[1]]
    for (line, column), text in changes.items():
        sheet.cell(row=line, column=headers.index(column) + 1, value=text)
    book.save(folder.xlsx)


def sync(folder, confirm):
    console = Console(record=True, width=100, file=io.StringIO())
    run_sync(folder, console, confirm)
    return console.export_text()


def dump(decision):
    return decision.model_dump(exclude={"at"}) if decision else None


def picked(by, pick, **changes):
    return {"by": by, "pick": pick, "fix": None, "fix_source": None, "edited": False, "note": ""} | changes


@pytest.mark.parametrize(
    ("line", "cells", "decision"),
    [
        (2, {"decision": "B", "decided by": "Ana"}, picked("Ana", "B")),
        (
            2,
            {"decision": "fix", "final question": "chair question", "final why hard": "chair why"}
            | {"decided by": "Ana"},
            picked("Ana", "fix", fix=CHAIR_FIX, fix_source="chair"),
        ),
        (
            2,
            {"decision": "fix", "final question": "my question", "final why hard": "my why"}
            | {"decided by": "Ana"},
            picked("Ana", "fix", fix={"question": "my question", "why hard": "my why"}, fix_source="own"),
        ),
        (
            2,
            {"decision": "fix", "final question": " chair question\n", "final why hard": "chair why "}
            | {"decided by": "Ana"},
            picked(
                "Ana",
                "fix",
                fix={"question": " chair question\n", "why hard": "chair why "},
                fix_source="chair",
            ),
        ),
    ],
)
def test_sync_copies_decisions(tmp_path, line, cells, decision):
    folder = make_folder(tmp_path)
    before = read_items(folder.jsonl)
    edit_sheet(folder, {(line, column): text for column, text in cells.items()})
    asked = []

    def confirm(question):
        asked.append((question, folder.lock.exists()))
        return True

    sync(folder, confirm)
    items = read_items(folder.jsonl)
    assert asked == [("Copy the new decisions into the JSONL?", True)]
    assert dump(items[line - 2].decision) == decision
    assert items[3 - line] == before[3 - line]
    if decision is not None:
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", items[line - 2].decision.at)
        assert items[line - 2].decision.at != T
    assert review_report(folder.path)[1] == []
    assert not folder.lock.exists()


@pytest.mark.parametrize(
    ("answer", "end", "rewritten"),
    [
        (False, "Nothing to copy. Change these cells back in the sheet and download it again.", False),
        (True, "Wrote pilot-10-dev.xlsx again from the JSONL.", True),
    ],
)
def test_sync_can_write_the_spreadsheet_again_when_only_model_text_differs(tmp_path, answer, end, rewritten):
    folder = make_folder(tmp_path)
    jsonl = folder.jsonl.read_bytes()
    edit_sheet(folder, {(2, "reason 1"): "my reason"})
    questions = []
    output = sync(folder, lambda question: questions.append(question) or answer)
    assert output == (
        'd001, reason 1: JSONL has "", the spreadsheet has "my reason", '
        "not copied, this text comes from the models\n" + end + "\n"
    )
    assert questions == ["Write the spreadsheet again from the JSONL? The edits in these cells will be lost."]
    assert folder.jsonl.read_bytes() == jsonl
    assert (review_report(folder.path)[1] == []) == rewritten


def test_sync_does_not_copy_model_text(tmp_path):
    folder = make_folder(tmp_path)
    before = read_items(folder.jsonl)
    changes = {(2, "reason 1"): "my reason", (3, "decision"): "drop", (3, "final question"): ""}
    edit_sheet(folder, changes | {(3, "final why hard"): ""})
    questions = []
    output = sync(folder, lambda question: questions.append(question) or True)
    assert output == (
        'd001, reason 1: JSONL has "", the spreadsheet has "my reason", '
        "not copied, this text comes from the models\n"
        "These rows already have a decision in the JSONL, and the sheet would change or remove it:\n"
        'd002, decision: JSONL has "fix", the spreadsheet has "drop"\n'
        'd002, final question: JSONL has "question from A", the spreadsheet has ""\n'
        'd002, final why hard: JSONL has "why A", the spreadsheet has ""\n'
        "Copied the decisions into pilot-10-dev.jsonl and wrote pilot-10-dev.xlsx again.\n"
    )
    assert questions == ["Change or remove these decisions?"]
    assert read_items(folder.jsonl)[0] == before[0]


COPY_NEW = "Copy the new decisions into the JSONL?"
COPIED = "Copied the decisions into pilot-10-dev.jsonl and wrote pilot-10-dev.xlsx again."
CHANGES = "These rows already have a decision in the JSONL, and the sheet would change or remove it:\n"
STALE = {(2, "decision"): "B", (2, "decided by"): "Ana"} | {
    (3, column): "" for column in ("decision", "final question", "final why hard", "decided by")
}
STALE_LINES = (
    'd001, decision: JSONL has "", the spreadsheet has "B"\n'
    'd001, decided by: JSONL has "", the spreadsheet has "Ana"\n'
    + CHANGES
    + 'd002, decision: JSONL has "fix", the spreadsheet has ""\n'
    'd002, final question: JSONL has "question from A", the spreadsheet has ""\n'
    'd002, final why hard: JSONL has "why A", the spreadsheet has ""\n'
    'd002, decided by: JSONL has "Sam", the spreadsheet has ""\n'
)
NOTE_LINES = CHANGES + 'd002, note: JSONL has "", the spreadsheet has "checked"\n'


@pytest.mark.parametrize(
    ("cells", "answers", "asked", "output", "decisions"),
    [
        (STALE, [False], [COPY_NEW], STALE_LINES + "Nothing was copied.\n", [None, dump(FROM_A)]),
        (
            STALE,
            [True, False],
            [COPY_NEW, "Also change or remove these decisions?"],
            STALE_LINES + f"Kept the JSONL's decision on d002.\n{COPIED}\n",
            [picked("Ana", "B"), dump(FROM_A)],
        ),
        (
            STALE,
            [True, True],
            [COPY_NEW, "Also change or remove these decisions?"],
            STALE_LINES + f"{COPIED}\n",
            [picked("Ana", "B"), None],
        ),
        (
            {(3, "note"): "checked"},
            [False],
            ["Change or remove these decisions?"],
            NOTE_LINES + "Nothing was copied.\n",
            [None, dump(FROM_A)],
        ),
        (
            {(3, "note"): "checked"},
            [True],
            ["Change or remove these decisions?"],
            NOTE_LINES + f"{COPIED}\n",
            [None, dump(FROM_A) | {"note": "checked"}],
        ),
    ],
)
def test_sync_asks_before_it_changes_or_removes_a_decision(
    tmp_path, cells, answers, asked, output, decisions
):
    folder = make_folder(tmp_path)
    edit_sheet(folder, cells)
    replies, questions = iter(answers), []
    assert sync(folder, lambda question: questions.append(question) or next(replies)) == output
    assert questions == asked
    assert [dump(item.decision) for item in read_items(folder.jsonl)] == decisions


def test_sync_when_both_files_match(tmp_path):
    folder = make_folder(tmp_path)
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    questions = []
    output = sync(folder, questions.append)
    assert output == "✓ pilot-10-dev: the JSONL and the spreadsheet match, nothing to copy\n"
    assert questions == []
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before


@pytest.mark.parametrize(
    ("cells", "problem"),
    [
        ({"decision": "B"}, "d001: the decision has no name in 'by'"),
        ({"decision": "fix", "decided by": "Ana"}, "d001: the fixed 'question' is empty"),
        (
            {"decision": "drop", "final question": "my question", "decided by": "Ana"},
            "d001: the decision is drop but has fixed text",
        ),
        (
            {"decision": "keep", "decided by": "Ana"},
            'd001: the decision must be A, B, fix or drop, not "keep"',
        ),
        (
            {"note": "ask Ana", "final question": "my question"},
            "d001: the decision is empty but the note, name or fixed text is filled",
        ),
    ],
)
def test_sync_needs_decided_by_and_a_whole_decision(tmp_path, cells, problem):
    folder = make_folder(tmp_path)
    edit_sheet(folder, {(2, column): text for column, text in cells.items()})
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    questions = []
    with pytest.raises(ValueError) as error:
        sync(folder, questions.append)
    assert str(error.value) == f"Nothing was copied from pilot-10-dev.xlsx:\n{problem}"
    assert questions == []
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before
    assert not folder.lock.exists()


def test_sync_stops_at_unsaved_picks(tmp_path):
    folder = make_folder(tmp_path)
    edit_sheet(folder, {(2, "decision"): "B", (2, "decided by"): "Ana"})
    folder.recovery.write_text('{"id": "d001", "note": "later"}\n')
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    questions = []
    with pytest.raises(ValueError) as error:
        sync(folder, questions.append)
    assert str(error.value) == (
        f"unsaved picks in {folder.recovery}, run bench review to restore or discard them"
    )
    assert questions == []
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before
    assert not folder.lock.exists()


def test_sync_stops_on_a_column_the_spreadsheet_has_twice(tmp_path):
    folder = make_folder(tmp_path)
    book = openpyxl.load_workbook(folder.xlsx)
    sheet = book.active
    sheet.cell(row=1, column=sheet.max_column + 1, value="decision")
    book.save(folder.xlsx)
    edit_sheet(folder, {(2, "decision"): "B", (2, "decided by"): "Ana"})
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    with pytest.raises(ValueError) as error:
        sync(folder, lambda question: True)
    assert str(error.value) == (
        "Nothing was copied from pilot-10-dev.xlsx:\nthe spreadsheet has the column decision twice"
    )
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before


def test_sync_stops_on_a_moved_row(tmp_path):
    folder = make_folder(tmp_path)
    write_workbook(read_items(folder.jsonl)[::-1], folder.xlsx)
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    with pytest.raises(ValueError) as error:
        sync(folder, lambda question: True)
    assert str(error.value) == (
        "Nothing was copied from pilot-10-dev.xlsx:\nthe rows are not in the JSONL's order, first at d002"
    )
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before


def test_sync_stops_on_a_spreadsheet_it_cannot_read(tmp_path):
    folder = make_folder(tmp_path)
    folder.xlsx.write_bytes(b"not a spreadsheet")
    before = folder.jsonl.read_bytes()
    with pytest.raises(ValueError) as error:
        sync(folder, lambda question: True)
    assert str(error.value) == (
        "Nothing was copied from pilot-10-dev.xlsx:\nthe spreadsheet cannot be read: File is not a zip file"
    )
    assert folder.jsonl.read_bytes() == before
    assert not folder.lock.exists()
