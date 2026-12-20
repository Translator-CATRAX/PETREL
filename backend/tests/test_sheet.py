import json
from pathlib import Path

import pytest

from petrel.core.drafts import Draft, Reading, Slot
from petrel.core.question import Question, Review
from petrel.core.question_types import load_question_types
from petrel.core.sheet import read_sheet, reviewed_questions, sheet_rows, write_sheet

DATA = Path(__file__).parent / "data" / "review"


def read_data(model, name):
    return [model.model_validate(json.loads(line)) for line in (DATA / name).read_text().splitlines()]


SLOTS = read_data(Slot, "slots.jsonl")
DRAFTS = read_data(Draft, "drafts.jsonl")
READINGS = read_data(Reading, "readings.jsonl")
TYPES = load_question_types(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")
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
HEADER = ",".join(COLUMNS) + "\r\n"


# exported is the cell that Google Sheets gave back after it imported the sheet and exported it as CSV
@pytest.mark.parametrize(
    "text, cell, exported",
    [
        ("plain", "plain", "plain"),
        ("=1+1", "'=1+1", "=1+1"),
        ("+1", "'+1", "+1"),
        ("-1", "'-1", "-1"),
        ("@me", "'@me", "@me"),
        ("'tis", "''tis", "'tis"),
        ('say "hi", ok', '"say ""hi"", ok"', '"say ""hi"", ok"'),
        ("line\nbreak", '"line\nbreak"', '"line\nbreak"'),
        ("🧬 é", "🧬 é", "🧬 é"),
        ("", "", ""),
    ],
)
def test_sheet_gives_back_the_same_text(text, cell, exported):
    row = dict.fromkeys(COLUMNS, text)
    sheet = write_sheet([row])
    assert sheet == HEADER + ",".join([cell] * 14) + "\r\n"
    assert read_sheet(sheet) == [row]
    assert read_sheet(HEADER + ",".join([exported] * 14) + "\r\n") == [row]


def test_sheet_without_a_column():
    header = ",".join(column for column in COLUMNS if column not in ("decision", "note"))
    with pytest.raises(ValueError, match="^the sheet has no column: decision, note$"):
        read_sheet(header + "\r\n")


@pytest.mark.parametrize(
    "drafts, readings, message",
    [
        (DRAFTS[1:], READINGS, "d001: no draft from claude-fable-5-2"),
        (DRAFTS, READINGS[:-1], "d003: gpt-6.3-astra did not read the draft of claude-opus-5-5"),
    ],
)
def test_sheet_needs_every_draft_and_reading(drafts, readings, message):
    with pytest.raises(ValueError) as error:
        sheet_rows(SLOTS, drafts, readings, TYPES)
    assert str(error.value) == message


def row(**cells):
    return (
        dict.fromkeys(COLUMNS, "")
        | {
            "question A": "question from A",
            "why hard A": "why A",
            "question B": "question from B",
            "why hard B": "why B",
        }
        | cells
    )


def test_reviewed_questions():
    rows = [
        row(id="d001", decision=" a "),
        row(
            id="d002", decision="Fix", **{"final question": "fixed\nquestion ", "final why hard": "why fixed"}
        ),
        row(id="d003", decision="B", note="the other one is too long"),
    ]
    assert reviewed_questions(SLOTS, rows, "example") == {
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
            writer="claude-fable-5-2 + gpt-6.3-astra",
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
    "cells, writer, question, why_hard",
    [
        ({}, "claude-opus-5-5", "question from A", "why A"),
        ({"question A": " ", "why hard A": ""}, "gpt-6.2-sol", "question from B", "why B"),
        ({"why hard A": "  "}, "claude-opus-5-5", "question from A", None),
    ],
)
def test_dropped_question(cells, writer, question, why_hard):
    [dropped] = reviewed_questions(SLOTS, [row(id="d003", decision="drop", **cells)], "example").values()
    assert (dropped.writer, dropped.question, dropped.why_hard) == (writer, question, why_hard)
    assert dropped.review == Review(by="example", decision="dropped")


@pytest.mark.parametrize(
    "rows, message",
    [
        ([row(id="d001")], 'row 2 (d001): the decision must be A, B, fix or drop, not ""'),
        (
            [row(id="d001", decision="A"), row(id="d002", decision="keep")],
            'row 3 (d002): the decision must be A, B, fix or drop, not "keep"',
        ),
        ([row(id="d001", decision="fix")], 'row 2 (d001): "final question" is empty'),
        (
            [row(id="d001", decision="fix", **{"final question": "fixed"})],
            'row 2 (d001): "final why hard" is empty',
        ),
        ([row(id="d002", decision="B", **{"why hard B": " "})], 'row 2 (d002): "why hard B" is empty'),
        ([row(id="d003", decision="A", **{"question A": ""})], 'row 2 (d003): "question A" is empty'),
        (
            [row(id="d002", decision="A", **{"final question": "fixed text"})],
            'row 2 (d002): "final question" is filled, but the decision is not fix',
        ),
        (
            [row(id="d003", decision="drop", **{"final why hard": "why fixed"})],
            'row 2 (d003): "final why hard" is filled, but the decision is not fix',
        ),
        ([row(id="d009", decision="A")], "row 2 (d009): no slot has this id"),
        (
            [row(id="d001", decision="A"), row(id="d001", decision="B")],
            "row 3 (d001): an earlier row has the same id",
        ),
    ],
)
def test_review_that_names_the_row(rows, message):
    with pytest.raises(ValueError) as error:
        reviewed_questions(SLOTS, rows, "example")
    assert str(error.value) == message
