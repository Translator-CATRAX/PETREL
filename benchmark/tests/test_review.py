import json

import pytest

from petrel_bench.sets.review import (
    Decision,
    Field,
    Item,
    Opinion,
    Recommendation,
    ReviewFolder,
    hold_lock,
    item_problems,
    open_folder,
    read_items,
    rename_problem,
    write_items,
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


def decision(**changes: object) -> Decision:
    fields: dict[str, object] = {"by": "sam", "pick": "A", "at": "2026-12-19T10:00:00Z"} | changes
    return Decision.model_validate(fields)


def test_folder_names_its_files(tmp_path):
    (tmp_path / "pilot-10-dev").mkdir()
    folder = open_folder(tmp_path / "pilot-10-dev")
    assert folder.name == "pilot-10-dev"
    assert folder.jsonl.name == "pilot-10-dev.jsonl"
    assert folder.xlsx.name == "pilot-10-dev.xlsx"
    assert folder.recovery.name == "pilot-10-dev.recovery.jsonl"
    assert folder.lock.name == "pilot-10-dev.lock"


@pytest.mark.parametrize(
    "names",
    [("~$pilot-10-dev.xlsx", "._pilot-10-dev.xlsx", "._pilot-10-dev.jsonl"), ("dropped-questions.jsonl",)],
    ids=["Excel and macOS side files", "dropped questions"],
)
def test_files_that_do_not_count_as_a_rename(tmp_path, names):
    folder = ReviewFolder(tmp_path / "pilot-20-dev")
    folder.path.mkdir()
    for name in names:
        (folder.path / name).write_bytes(b"x")
    assert rename_problem(folder) is None


def test_open_folder_refuses_a_missing_folder(tmp_path):
    with pytest.raises(ValueError) as error:
        open_folder(tmp_path / "missing")
    assert str(error.value) == f"question set {tmp_path / 'missing'} does not exist"


def test_items_round_trip(tmp_path):
    odd = "a − b А =1+1\nsecond line"
    items = [
        make_item("x001", context=[Field(label="topic", text=odd)]),
        make_item("x002", decision=decision(note=odd)),
    ]
    path = tmp_path / "items.jsonl"
    write_items(items, path)
    assert read_items(path) == items
    assert [p.name for p in tmp_path.iterdir()] == ["items.jsonl"]


def test_read_items_names_the_bad_line(tmp_path):
    path = tmp_path / "items.jsonl"
    write_items([make_item()], path)
    with path.open("a") as file:
        file.write('{"id": 1}\n')
    with pytest.raises(ValueError, match="items.jsonl line 2"):
        read_items(path)


def test_read_items_names_a_line_that_is_not_json(tmp_path):
    path = tmp_path / "items.jsonl"
    path.write_text("not json\n")
    with pytest.raises(ValueError, match="items.jsonl line 1"):
        read_items(path)


def test_lock_refuses_a_second_holder(tmp_path):
    (tmp_path / "pilot").mkdir()
    folder = open_folder(tmp_path / "pilot")
    with hold_lock(folder):
        with pytest.raises(ValueError, match="pilot.lock") as error:
            with hold_lock(folder):
                pass
        assert str(error.value).startswith("another petrel command is using ")
        assert folder.lock.exists()
    assert not folder.lock.exists()


FIX = {"question": "Fixed?", "why hard": "because"}


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ("same id", "x001: another item has the same id"),
        ("fix none", "x001: the decision is fix but has no fixed text"),
        ("fix no why", "x001: the fixed text has no 'why hard'"),
        ("fix empty question", "x001: the fixed 'question' is empty"),
        ("A with fix", "x001: the decision is A but has fixed text"),
        ("empty by", "x001: the decision has no name in 'by'"),
        ("recommendation fix none", "x001: the recommendation is fix but has no fixed text"),
        ("panel fix with A", "x001: the opinion of r1 is A but has fixed text"),
        ("same author", "x001: A and B have the same author"),
        ("control in a note", "x001: decision.note has a character that a spreadsheet cannot hold"),
        ("control in a field", "x001: sides.B.why hard has a character that a spreadsheet cannot hold"),
    ],
)
def test_item_problems(changes, problem):
    items = {
        "same id": [make_item(), make_item()],
        "fix none": [make_item(decision=decision(pick="fix"))],
        "fix no why": [make_item(decision=decision(pick="fix", fix={"question": "Fixed?"}))],
        "fix empty question": [make_item(decision=decision(pick="fix", fix=FIX | {"question": " "}))],
        "A with fix": [make_item(decision=decision(fix=FIX))],
        "empty by": [make_item(decision=decision(by=""))],
        "recommendation fix none": [
            make_item(recommendation=Recommendation(by="chair", votes={"fix": 3}, pick="fix", reason="r"))
        ],
        "panel fix with A": [
            make_item(
                panel=[
                    {
                        "reviewer": "r1",
                        "first": Opinion(pick="A", reason="r"),
                        "final": Opinion(pick="A", reason="r", fix=FIX),
                    }
                ]
            )
        ],
        "same author": [make_item(authors={"A": "w", "B": "w"})],
        "control in a note": [make_item(decision=decision(note="pasted\x0bnote"))],
        "control in a field": [
            make_item(
                sides={
                    "A": [Field(label="question", text="What treats asthma?")],
                    "B": [Field(label="question", text="Which?"), Field(label="why hard", text="y\x01")],
                }
            )
        ],
    }[changes]
    assert item_problems(items) == [problem]


def test_a_good_fix_has_no_problems():
    assert item_problems([make_item(decision=decision(pick="fix", fix=FIX | {"extra": ""}))]) == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"sides": {"A": []}}, "sides need both A and B"),
        ({"authors": {"A": "writer-one"}}, "authors need both A and B"),
    ],
)
def test_read_items_needs_both_sides(tmp_path, change, message):
    path = tmp_path / "items.jsonl"
    write_items([make_item()], path)
    broken = json.loads(path.read_text()) | change
    path.write_text(path.read_text() + json.dumps(broken) + "\n")
    with pytest.raises(ValueError, match=f"items.jsonl line 2: .*{message}"):
        read_items(path)


def test_a_panel_fault_is_reported_once():
    opinion = Opinion(pick="A", reason="r", fix=FIX)
    item = make_item(panel=[{"reviewer": "r1", "first": opinion, "final": opinion}])
    assert item_problems([item]) == ["x001: the opinion of r1 is A but has fixed text"]
