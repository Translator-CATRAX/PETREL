import json
from pathlib import Path

import pytest

from petrel_bench.questions.question import Question, Review
from petrel_bench.sets.drafts import Slot
from petrel_bench.sets.review import Decision, Field, Item, Recommendation, open_folder
from petrel_bench.sets.save import question_files, saved_questions, write_questions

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


def test_a_dropped_answer_keeps_the_first_draft_that_can_be_saved():
    item = make_item("d001", Decision(by="example", pick="drop", at=T), {"why hard A": " "})
    [dropped] = saved_questions(SLOTS, [item]).values()
    assert (dropped.writer, dropped.question, dropped.why_hard) == (
        "gpt-6.3-astra",
        "question from B",
        "why B",
    )


@pytest.mark.parametrize(
    "texts",
    [
        {"question A": "", "why hard A": "", "question B": "", "why hard B": ""},
        {"why hard A": "", "why hard B": " "},
    ],
    ids=["both skipped", "no why hard"],
)
def test_a_dropped_row_without_a_draft_that_can_be_saved_has_no_file(texts):
    items = [make_item("d001", Decision(by="example", pick="drop", at=T), texts)]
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
    with pytest.raises(ValueError, match="d009: no question plan has this id"):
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
        ("d009", Decision(by="e", pick="A", at=T), {}, "d009: no question plan has this id"),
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
    assert str(error.value) == "d001: the row does not match its question plan in question-plans.jsonl"
