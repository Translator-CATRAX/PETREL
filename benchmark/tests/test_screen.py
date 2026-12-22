import io
import json
import re

import openpyxl
import pytest
from rich.console import Console

from petrel_bench.screen import render, run_review, run_validate
from petrel_bench.sets.review import (
    Decision,
    Field,
    Item,
    Opinion,
    PanelReview,
    Recommendation,
    ReviewFolder,
    open_folder,
    read_items,
    write_items,
)
from petrel_bench.sets.workbook import read_workbook, review_report, write_workbook

CHAIR_FIX = {"question": "Which drugs treat asthma?", "why hard": "It names no drug."}
CHAIR = Recommendation.model_validate(
    {"by": "chair", "votes": {"B": 1, "fix": 2}, "pick": "fix", "reason": "Both are close.", "fix": CHAIR_FIX}
)
CHAIR_TEXT = "## question\nWhich drugs treat asthma?\n\n## why hard\nIt names no drug.\n"
VALIDATE_FIRST = "Run petrel bench validate to keep the JSONL or the Sheet version of each row."


def make_item(id_: str, **changes: object) -> Item:
    fields: dict[str, object] = {
        "id": id_,
        "kind": "question_pair",
        "context": [
            Field(label="topic", text="asthma (MONDO:0004976)"),
            Field(label="hard with", text="Use a nickname."),
            Field(label="example answers", text=""),
        ],
        "sides": {
            "A": [
                Field(label="question", text="What treats asthma?"),
                Field(label="why hard", text="It is short."),
            ],
            "B": [
                Field(label="question", text="Which drugs help asthma?"),
                Field(label="why hard", text="It is vague."),
            ],
        },
        "editable": ["question", "why hard"],
        "authors": {"A": "claude-opus-5-6", "B": "gpt-6.3-astra"},
        "recommendation": CHAIR,
    }
    return Item.model_validate(fields | changes)


def slot_line(id_: str) -> str:
    slot = {
        "id": id_,
        "split": "dev",
        "kind": "refuse",
        "topic": {"id": "MONDO:0004976", "name": "asthma"},
        "refuse_kind": "dose",
        "hint": "Use a nickname.",
        "writers": ["claude-opus-5-6", "gpt-6.3-astra"],
    }
    return json.dumps(slot) + "\n"


def make_folder(tmp_path, count: int = 3) -> ReviewFolder:
    path = tmp_path / "pilot-10-dev"
    path.mkdir()
    folder = open_folder(path)
    items = [make_item(f"x00{number}") for number in range(1, count + 1)]
    folder.plans.write_text("".join(slot_line(item.id) for item in items), encoding="utf-8")
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    return folder


class Script:
    def __init__(self, *replies: object) -> None:
        self.replies = list(replies)
        self.asked: list[object] = []

    def __call__(self, *asked: object) -> object:
        self.asked += asked
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def review(
    folder, keys, confirm: Script, edit: Script | None = None, by: str = "Sam", blind: bool = False
) -> str:
    console = Console(record=True, width=100, file=io.StringIO())
    run_review(folder, by, console, keys, edit or Script(), confirm, blind)
    return console.export_text()


def picked(pick: str, **changes: object) -> dict[str, object]:
    return {
        "by": "Sam",
        "pick": pick,
        "fix": None,
        "fix_source": None,
        "edited": False,
        "note": "",
    } | changes


def decisions(folder) -> list[dict[str, object] | None]:
    return [
        item.decision.model_dump(exclude={"at"}) if item.decision else None
        for item in read_items(folder.jsonl)
    ]


def test_decide_and_save(tmp_path):
    folder = make_folder(tmp_path)
    keys, confirm = Script("a", "b", "q"), Script(True)
    output = review(folder, keys, confirm)
    assert decisions(folder) == [picked("A"), picked("B"), None]
    times = [item.decision.at for item in read_items(folder.jsonl) if item.decision]
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at) for at in times)
    rows = read_workbook(folder.xlsx)
    assert [(row["decision"], row["decided by"]) for row in rows] == [("A", "Sam"), ("B", "Sam"), ("", "")]
    assert (keys.replies, confirm.asked) == ([], ["Save results?"])
    assert "Saved pilot-10-dev.jsonl and pilot-10-dev.xlsx." in output
    assert sorted(path.name for path in folder.path.iterdir()) == [
        "pilot-10-dev.jsonl",
        "pilot-10-dev.xlsx",
        "question-plans.jsonl",
        "questions",
    ]


def test_blind_review_shows_the_panel_only_after_a_pick(tmp_path):
    folder = make_folder(tmp_path, 2)
    # The chair says fix. After a the row stays open with the chair's reason, and b changes the pick
    output = review(folder, Script("a", "b", "q"), Script(True), blind=True)
    assert decisions(folder) == [picked("B"), None]
    assert output.count("hidden until you decide") == 2
    assert output.count("Both are close.") == 1
    assert "You picked A and the chair fix. Pick again or press j." in output


def test_blind_fix_does_not_start_from_the_chairs_text(tmp_path):
    folder = make_folder(tmp_path, 1)
    edit = Script(CHAIR_TEXT)
    review(folder, Script("f", "q"), Script(True), edit, blind=True)
    assert edit.asked == ["## question\nWhat treats asthma?\n\n## why hard\nIt is short.\n"]


def test_saving_the_review_writes_question_files(tmp_path):
    folder = make_folder(tmp_path)
    review(folder, Script("a", "d", "q"), Script(True))
    files = sorted(path.name for path in folder.questions.iterdir())
    assert files == ["x001.yaml", "x002.yaml"]
    assert (folder.questions / "x001.yaml").read_text() == (
        "id: x001\n"
        "writer: claude-opus-5-6\n"
        "split: dev\n"
        "question: What treats asthma?\n"
        "kind: refuse\n"
        "why_hard: It is short.\n"
        "refuse_kind: dose\n"
        "review:\n"
        "  by: Sam\n"
        "  decision: kept\n"
    )


def test_quit_without_saving(tmp_path):
    folder = make_folder(tmp_path)
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    output = review(folder, Script("a", "q"), Script(False))
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before
    assert "Nothing was saved." in output
    assert sorted(path.name for path in folder.path.iterdir()) == [
        "pilot-10-dev.jsonl",
        "pilot-10-dev.xlsx",
        "question-plans.jsonl",
    ]


def test_all_decided_goes_to_the_save_question(tmp_path):
    folder = make_folder(tmp_path, count=2)
    keys, confirm = Script("a", "d"), Script(True)
    output = review(folder, keys, confirm)
    assert "All items are decided. 2 decided: 1 A, 0 B, 0 fix, 1 drop" in output
    assert (keys.replies, confirm.asked) == ([], ["Save results?"])
    assert decisions(folder) == [picked("A"), picked("drop")]


def test_changing_decisions_when_all_were_decided(tmp_path):
    folder = make_folder(tmp_path, count=2)
    earlier = Decision(by="earlier", pick="A", at="2026-12-19T10:00:00Z")
    items = [item.model_copy(update={"decision": earlier}) for item in read_items(folder.jsonl)]
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    keys, confirm = Script("b", "a", "q"), Script(True)
    output = review(folder, keys, confirm)
    assert (keys.replies, confirm.asked) == ([], ["Save results?"])
    assert "Every item already has a decision. 2 decided: 2 A, 0 B, 0 fix, 0 drop" in output
    assert "All items are decided" not in output
    assert decisions(folder) == [picked("B"), picked("A")]


@pytest.mark.parametrize(("restore", "expected"), [(True, [picked("A"), None, None]), (False, [None] * 3)])
def test_recovery_after_a_crash(tmp_path, restore, expected):
    folder = make_folder(tmp_path)
    confirm = Script(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        review(folder, Script("a", KeyboardInterrupt()), confirm)
    assert confirm.asked == ["Save results?"]
    lines = [json.loads(line) for line in folder.recovery.read_text().splitlines()]
    assert [(line["id"], line["decision"]["pick"], line["decision"]["by"]) for line in lines] == [
        ("x001", "A", "Sam")
    ]
    assert not folder.lock.exists()
    confirm, kept = Script(restore, True), []

    def quit_key():
        kept.append(folder.recovery.exists())
        return "q"

    review(folder, quit_key, confirm)
    assert confirm.asked == ["Restore the unsaved picks from last time?", "Save results?"]
    assert kept == [restore]
    assert decisions(folder) == expected
    assert not folder.recovery.exists()


@pytest.mark.parametrize(
    ("recommendation", "replace", "text", "fix", "source", "edited"),
    [
        (CHAIR, ("", ""), CHAIR_TEXT, CHAIR_FIX, "chair", False),
        (
            CHAIR,
            ("drugs", "medicines"),
            CHAIR_TEXT,
            {"question": "Which medicines treat asthma?", "why hard": "It names no drug."},
            "chair",
            True,
        ),
        (
            Recommendation.model_validate(
                {"by": "chair", "votes": {"B": 3}, "pick": "B", "reason": "Clear."}
            ),
            ("", ""),
            "## question\nWhat treats asthma?\n\n## why hard\nIt is short.\n",
            {"question": "What treats asthma?", "why hard": "It is short."},
            "A",
            False,
        ),
    ],
)
def test_fix_from_the_recommendation(tmp_path, recommendation, replace, text, fix, source, edited):
    folder = make_folder(tmp_path)
    items = read_items(folder.jsonl)
    items[0] = items[0].model_copy(update={"recommendation": recommendation})
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    edit = Script(text.replace(*replace))
    review(folder, Script("f", "q"), Script(True), edit)
    assert edit.asked == [text]
    assert decisions(folder) == [picked("fix", fix=fix, fix_source=source, edited=edited), None, None]


EMPTY_SIDE = [Field(label="question", text=""), Field(label="why hard", text="")]


@pytest.mark.parametrize(
    ("skipped", "text", "reply", "fix", "source"),
    [
        (
            "A",
            "## question\nWhich drugs help asthma?\n\n## why hard\nIt is vague.\n",
            "## question\nWhich drugs help asthma?\n\n## why hard\nIt is vague.\n",
            {"question": "Which drugs help asthma?", "why hard": "It is vague."},
            "B",
        ),
        (
            "AB",
            "## question\n\n\n## why hard\n\n",
            "## question\nWhat treats asthma in children?\n\n## why hard\nIt names no drug.\n",
            {"question": "What treats asthma in children?", "why hard": "It names no drug."},
            "own",
        ),
    ],
)
def test_fix_starts_from_a_draft_that_was_written(tmp_path, skipped, text, reply, fix, source):
    folder = make_folder(tmp_path)
    items = read_items(folder.jsonl)
    sides = {side: EMPTY_SIDE if side in skipped else items[0].sides[side] for side in ("A", "B")}
    no_fix = Recommendation.model_validate(
        {"by": "chair", "votes": {"B": 3}, "pick": "B", "reason": "Clear."}
    )
    items[0] = items[0].model_copy(update={"recommendation": no_fix, "sides": sides})
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    edit = Script(reply)
    review(folder, Script("f", "q"), Script(True), edit)
    assert edit.asked == [text]
    assert decisions(folder) == [picked("fix", fix=fix, fix_source=source), None, None]


def test_a_pick_that_cannot_be_saved_leaves_the_row_open(tmp_path):
    folder = make_folder(tmp_path)
    items = read_items(folder.jsonl)
    items[0] = items[0].model_copy(update={"sides": {"A": items[0].sides["A"], "B": EMPTY_SIDE}})
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    keys = Script("b", "a", "q")
    output = review(folder, keys, Script(True))
    assert keys.replies == []
    assert "the 'question' of B is empty\nNothing is decided." in output
    assert decisions(folder) == [picked("A"), None, None]


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (None, "The editor was closed without saving."),
        ("## question\nWhich drugs treat asthma?\n", 'The edited text has no "## why hard" line.'),
        ("## question\n\n## why hard\nIt names no drug.\n", "The question is empty."),
    ],
)
def test_editor_closed_without_saving_decides_nothing(tmp_path, reply, message):
    folder = make_folder(tmp_path)
    keys = Script("f", "q")
    output = review(folder, keys, Script(True), Script(reply))
    assert keys.replies == []
    assert message in output
    assert "Nothing is decided." in output
    assert decisions(folder) == [None, None, None]


def test_notes_join_the_decision(tmp_path, monkeypatch):
    folder = make_folder(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("check the dose\nneeds a source\nchanged my mind\n"))
    output = review(folder, Script("n", "a", "b", "n", "p", "n", "q"), Script(True))
    assert decisions(folder) == [
        picked("A", note="check the dose"),
        picked("B", note="changed my mind"),
        None,
    ]
    assert "The notes on x003 were not saved, because those items have no decision." in output


def test_enter_on_an_empty_note_keeps_the_note(tmp_path, monkeypatch):
    folder = make_folder(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("check the dose\n\n"))
    output = review(folder, Script("n", "a", "p", "n", "q"), Script(True))
    assert decisions(folder) == [picked("A", note="check the dose"), None, None]
    assert "Current note: check the dose\nNew note, or Enter to keep it: " in output


def test_typed_text_loses_control_characters(tmp_path, monkeypatch):
    folder = make_folder(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("pasted\x0bnote\n"))
    edit = Script(CHAIR_TEXT.replace("drugs ", "drugs\x0b"))
    review(folder, Script("n", "f", "q"), Script(True), edit)
    fixed = picked("fix", fix=CHAIR_FIX, fix_source="chair", note="pasted note")
    assert decisions(folder) == [fixed, None, None]
    assert review_report(folder.path)[1] == []


def test_lock_blocks_a_second_review(tmp_path):
    folder = make_folder(tmp_path)
    folder.lock.touch()
    with pytest.raises(ValueError, match="another petrel command is using"):
        review(folder, Script(), Script())
    assert folder.lock.exists()


def edit_sheet(folder, line, cells):
    book = openpyxl.load_workbook(folder.xlsx)
    sheet = book.active
    headers = [cell.value for cell in sheet[1]]
    for column, text in cells.items():
        sheet.cell(row=line, column=headers.index(column) + 1, value=text)
    book.save(folder.xlsx)


@pytest.mark.parametrize(
    ("column", "text", "difference"),
    [
        ("decision", "B", 'x002, decision: JSONL has "", the spreadsheet has "B"'),
        ("votes", "B 3", 'x002, votes: JSONL has "B 1, fix 2", the spreadsheet has "B 3"'),
    ],
)
def test_review_points_to_validate_when_the_files_differ(tmp_path, column, text, difference):
    folder = make_folder(tmp_path)
    edit_sheet(folder, 3, {column: text})
    with pytest.raises(ValueError) as error:
        review(folder, Script(), Script())
    assert str(error.value) == f"pilot-10-dev does not pass bench validate:\n{difference}\n{VALIDATE_FIRST}"


def test_review_stops_without_the_question_plans(tmp_path):
    folder = make_folder(tmp_path)
    folder.plans.unlink()
    message = f"question-plans.jsonl is missing in {folder.path}, make the set with petrel bench prepare"
    with pytest.raises(ValueError) as error:
        review(folder, Script(), Script())
    assert str(error.value) == message
    assert not folder.lock.exists()


def test_review_stops_at_start_when_the_plans_do_not_match(tmp_path):
    folder = make_folder(tmp_path)
    folder.plans.write_text(slot_line("x001") + slot_line("x002"))
    with pytest.raises(ValueError) as error:
        review(folder, Script(), Script())
    assert str(error.value) == "x003: no question plan has this id"
    assert not folder.lock.exists()


def test_review_stops_at_a_torn_last_plan_without_changing_it(tmp_path):
    folder = make_folder(tmp_path)
    text = folder.plans.read_text() + '{"id": "x004"'
    folder.plans.write_text(text)
    with pytest.raises(ValueError) as error:
        review(folder, Script(), Script())
    assert str(error.value) == (
        "question-plans.jsonl does not end with a newline, so its last question plan may be cut. "
        "If that line is whole, add the newline. "
        "If it is cut, put the file back from a copy or make a new set"
    )
    assert folder.plans.read_text() == text


def test_a_save_with_plans_that_stopped_matching_writes_nothing(tmp_path):
    folder = make_folder(tmp_path)
    before = (folder.jsonl.read_bytes(), folder.xlsx.read_bytes())
    plans = folder.plans

    def break_plans(_: str) -> bool:
        plans.write_text(slot_line("x001"))
        return True

    console = Console(file=io.StringIO(), width=100)
    with pytest.raises(ValueError) as error:
        run_review(folder, "Sam", console, Script("a", "q"), Script(), break_plans)
    assert str(error.value) == (
        "x002: no question plan has this id\n"
        f"The picks are kept in {folder.recovery}, and the next petrel bench review offers to restore them"
    )
    assert (folder.jsonl.read_bytes(), folder.xlsx.read_bytes()) == before
    assert folder.recovery.exists()
    assert not folder.lock.exists()


def test_review_stops_when_validate_fails(tmp_path):
    folder = make_folder(tmp_path)
    folder.xlsx.unlink()
    with pytest.raises(ValueError, match=re.escape(f"the spreadsheet is missing: {folder.xlsx}")):
        review(folder, Script(), Script())
    assert sorted(path.name for path in folder.path.iterdir()) == [
        "pilot-10-dev.jsonl",
        "question-plans.jsonl",
    ]


@pytest.mark.parametrize(
    ("count", "recovery", "by", "message"),
    [
        (0, None, "Sam", "pilot-10-dev.jsonl has no items"),
        (3, None, " ", "the name is empty"),
        (3, "not json\n", "Sam", "pilot-10-dev.recovery.jsonl line 1: "),
        (3, '{"id": "x009", "note": "later"}\n', "Sam", "pilot-10-dev.recovery.jsonl line 1: no item x009"),
        (
            3,
            '{"id": "x001"}\n',
            "Sam",
            "pilot-10-dev.recovery.jsonl line 1: Value error, a line needs exactly one of decision and note",
        ),
        (
            3,
            '{"id": "x001", "decision": {"by": "Sam", "pick": "fix", "at": "2026-12-19T10:00:00Z"}}\n',
            "Sam",
            "pilot-10-dev.recovery.jsonl line 1: x001: the decision is fix but has no fixed text",
        ),
        (
            3,
            '{"id": "x001", "decision": {"by": " ", "pick": "A", "at": "2026-12-19T10:00:00Z"}}\n',
            "Sam",
            "pilot-10-dev.recovery.jsonl line 1: x001: the decision has no name in 'by'",
        ),
    ],
)
def test_review_refuses_to_start(tmp_path, count, recovery, by, message):
    folder = make_folder(tmp_path, count=count)
    if recovery is not None:
        folder.recovery.write_text(recovery)
    before = folder.jsonl.read_bytes()
    with pytest.raises(ValueError, match=message):
        review(folder, Script(), Script(True), by=by)
    assert folder.jsonl.read_bytes() == before
    assert (folder.lock.exists(), folder.recovery.exists()) == (False, recovery is not None)


def test_restore_replays_notes(tmp_path):
    folder = make_folder(tmp_path)
    lines = [
        {"id": "x001", "note": "check the dose"},
        {"id": "x002", "decision": {"by": "Sam", "pick": "B", "at": "2026-12-19T10:00:00Z"}},
        {"id": "x002", "note": "changed my mind"},
    ]
    folder.recovery.write_text("".join(json.dumps(line) + "\n" for line in lines))
    output = review(folder, Script("a", "q"), Script(True, True))
    assert "note: check the dose" in output
    assert decisions(folder) == [
        picked("A", note="check the dose"),
        picked("B", note="changed my mind"),
        None,
    ]


def words(prefix: str) -> list[str]:
    return [f"{prefix}{number:03d}" for number in range(80)]


@pytest.mark.parametrize(("width", "side_by_side"), [(80, False), (160, True)])
def test_render_shows_all_text(width, side_by_side):
    question = " ".join(words("q")) + "?"
    assert len(question) == 400
    item = make_item(
        "dev003",
        sides={
            "A": [Field(label="question", text=question), Field(label="why hard", text="It is long.")],
            "B": [
                Field(label="question", text="Which drugs help asthma?"),
                Field(label="why hard", text="It keeps [brackets] and [/] as typed."),
            ],
        },
        panel=[
            PanelReview(
                reviewer="seat-one",
                first=Opinion(pick="A", reason="short"),
                final=Opinion(pick="fix", reason=" ".join(words("r")), fix=CHAIR_FIX),
            )
        ],
        recommendation=CHAIR.model_copy(update={"fix": {"question": " ".join(words("f")), "why hard": "z"}}),
    )
    console = Console(record=True, width=width, file=io.StringIO())
    render(item, 3, 10, 2, console)
    output = console.export_text()
    assert output.splitlines()[0] == "dev003   3 of 10   2 decided"
    for prefix in "qrf":
        assert re.findall(rf"{prefix}\d\d\d", output) == words(prefix)
    assert "It keeps [brackets] and [/] as typed." in output
    lines = output.splitlines()
    assert any("q000" in line and "Which drugs help asthma?" in line for line in lines) == side_by_side


SAM_A = Decision(by="Sam", pick="A", at="2026-12-19T10:00:00Z")
ANA_A = Decision(by="Ana", pick="A", at="2026-12-19T11:00:00Z")
ANA_B = Decision(by="Ana", pick="B", at="2026-12-19T11:00:00Z")
MATCH = "✓ pilot-10-dev: 3 rows, {} decided, the JSONL and the spreadsheet match\n"


def decide(items: list[Item], **decisions: Decision) -> list[Item]:
    return [item.model_copy(update={"decision": decisions.get(item.id, item.decision)}) for item in items]


def validate(folder, keys=None, confirm=None, interactive=True) -> tuple[bool, str]:
    console = Console(record=True, width=80, file=io.StringIO())
    valid = run_validate(folder, console, keys or Script(), confirm or Script(), interactive)
    return valid, console.export_text()


def files(folder) -> dict[str, bytes | None]:
    return {path.name: path.read_bytes() if path.is_file() else None for path in folder.path.iterdir()}


def test_validate_keeps_the_chosen_version_per_row(tmp_path):
    folder = make_folder(tmp_path)
    write_workbook(decide(read_items(folder.jsonl), x001=ANA_B, x002=ANA_A), folder.xlsx)
    keys = Script("j", "s")
    valid, output = validate(folder, keys)
    assert (valid, keys.replies) == (True, [])
    assert output.endswith(
        "Chose the Sheet version of x002.\n"
        "Saved pilot-10-dev.jsonl and pilot-10-dev.xlsx.\n"
        "Wrote the decided questions into questions/.\n" + MATCH.format(1)
    )
    assert decisions(folder) == [None, picked("A", by="Ana"), None]
    assert sorted(path.name for path in folder.questions.iterdir()) == ["x002.yaml"]
    assert validate(folder, interactive=False) == (True, MATCH.format(1))


def test_enter_takes_the_suggestion(tmp_path):
    folder = make_folder(tmp_path)
    items = read_items(folder.jsonl)
    write_items(decide(items, x002=SAM_A), folder.jsonl)
    write_workbook(decide(items, x001=ANA_B, x002=ANA_B), folder.xlsx)
    keys = Script("\r", "\r", "j")
    valid, output = validate(folder, keys)
    assert (valid, keys.replies) == (True, [])
    assert decisions(folder) == [picked("B", by="Ana"), picked("A"), None]
    assert [line for line in output.splitlines() if line.startswith(("Suggestion", "No ", "There is"))] == [
        "Suggestion: keep the Sheet version",
        "No suggestion",
        "There is no suggestion here, so choose j or s.",
    ]


def test_q_writes_nothing(tmp_path):
    folder = make_folder(tmp_path)
    write_workbook(decide(read_items(folder.jsonl), x001=ANA_B), folder.xlsx)
    before = files(folder)
    keys = Script("x", "q")
    valid, output = validate(folder, keys)
    assert (valid, keys.replies) == (False, [])
    assert files(folder) == before
    assert output == (
        "pilot-10-dev: the JSONL and the spreadsheet differ in 1 row\n"
        "x001   1 of 1\n"
        "╭────────────┬────────────────────────────────┬────────────────────────────────╮\n"
        "│ column     │ JSONL                          │ Sheet                          │\n"
        "├────────────┼────────────────────────────────┼────────────────────────────────┤\n"
        "│ decision   │                                │  B                             │\n"
        "│ decided by │                                │ Ana                            │\n"
        "╰────────────┴────────────────────────────────┴────────────────────────────────╯\n"
        "Suggestion: keep the Sheet version\n"
        "j JSONL version   s Sheet version   Enter suggestion   q quit without writing\n"
        "Use one of these keys.\n"
        "Nothing was written.\n"
    )


def cells(changes: dict[str, str]):
    return lambda folder: edit_sheet(folder, 2, changes)


def write_both(folder, items: list[Item]) -> None:
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)


def unsavable(items: list[Item]) -> list[Item]:
    sides = {"A": EMPTY_SIDE, "B": items[0].sides["B"]}
    return [items[0].model_copy(update={"sides": sides, "decision": SAM_A}), *items[1:]]


@pytest.mark.parametrize(
    ("spoil", "problem"),
    [
        pytest.param(
            lambda folder: folder.recovery.write_text('{"id": "x001", "note": "later"}\n'),
            "unsaved picks in {recovery}, run petrel bench review to restore or discard them",
            id="unsaved picks",
        ),
        pytest.param(
            lambda folder: folder.xlsx.write_bytes(b"not a spreadsheet"),
            "the spreadsheet cannot be read: File is not a zip file",
            id="unreadable spreadsheet",
        ),
        pytest.param(
            lambda folder: write_workbook(read_items(folder.jsonl)[::-1], folder.xlsx),
            "the rows are not in the JSONL's order, first at x003",
            id="moved rows",
        ),
        pytest.param(
            lambda folder: folder.plans.unlink(),
            "question-plans.jsonl is missing in {path}, make the set with petrel bench prepare",
            id="no plans",
        ),
        pytest.param(
            lambda folder: write_both(folder, unsavable(read_items(folder.jsonl))),
            "x001: the 'question' of A is empty",
            id="a JSONL row that cannot be saved",
        ),
    ],
)
def test_broken_structure_is_reported_and_nothing_changes(tmp_path, spoil, problem):
    folder = make_folder(tmp_path)
    spoil(folder)
    before = files(folder)
    valid, output = validate(folder)
    line = problem.format(recovery=folder.recovery, path=folder.path)
    assert (valid, output) == (False, f"✗ pilot-10-dev: 1 problem\n{line}\n")
    assert files(folder) == before


@pytest.mark.parametrize(
    ("answer", "end", "names"),
    [
        (
            True,
            "Wrote the decided questions into questions/.\n" + MATCH.format(2),
            ["x001.yaml", "x002.yaml"],
        ),
        (False, "questions/ was not changed.\n", [".DS_Store", "stray.yaml", "x001.yaml"]),
    ],
)
def test_validate_offers_to_write_question_files_again(tmp_path, answer, end, names):
    folder = make_folder(tmp_path)
    items = decide(read_items(folder.jsonl), x001=SAM_A, x002=SAM_A)
    write_items(items, folder.jsonl)
    write_workbook(items, folder.xlsx)
    folder.questions.mkdir()
    (folder.questions / "x001.yaml").write_text("id: x001\n")
    (folder.questions / "stray.yaml").write_text("id: stray\n")
    (folder.questions / ".DS_Store").write_bytes(b"\x00\x87")
    asked = []

    def confirm(question):
        asked.append((question, folder.lock.exists()))
        return answer

    valid, output = validate(folder, confirm=confirm)
    assert (valid, asked) == (answer, [("Write questions/ again from the JSONL?", True)])
    assert output == (
        "questions/stray.yaml is extra\n"
        "questions/x001.yaml differs from the JSONL\n"
        "questions/x002.yaml is missing\n" + end
    )
    assert sorted(path.name for path in folder.questions.iterdir()) == names
    assert not folder.lock.exists()


@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize("name", ["PETREL | Review | pilot-10-dev.xlsx", "pilot-10-dev-backup.xlsx"])
def test_validate_stops_at_another_spreadsheet(tmp_path, name, interactive):
    folder = make_folder(tmp_path)
    (folder.path / name).write_bytes(folder.xlsx.read_bytes())
    # A row that differs would make validate ask, and the comparison would not use the download
    edit_sheet(folder, 3, {"decision": "B", "decided by": "Kim"})
    before = files(folder)
    assert validate(folder, interactive=interactive) == (
        False,
        f"found {name}. If it is the download, save it as pilot-10-dev.xlsx. "
        "If not, move it out of the folder\n",
    )
    assert files(folder) == before


def test_validate_ignores_files_that_excel_and_macos_add(tmp_path):
    folder = make_folder(tmp_path)
    # Excel writes ~$<name> while the file is open, and macOS writes ._<name> on some drives
    for name in ("~$pilot-10-dev.xlsx", "._pilot-10-dev.xlsx"):
        (folder.path / name).write_bytes(b"x" * 165)
    assert validate(folder, interactive=False) == (True, MATCH.format(0))


CHAIR_DECIDED = Decision(by="Sam", pick="fix", fix=CHAIR_FIX, fix_source="chair", at="2026-12-19T10:00:00Z")
NO_RECOMMENDATION = dict.fromkeys(
    ("votes", "recommended", "recommendation reason", "recommended question", "recommended why hard"), ""
)


def chair_fix_without_recommendation(folder) -> None:
    write_both(folder, decide(read_items(folder.jsonl), x001=CHAIR_DECIDED))
    edit_sheet(folder, 2, NO_RECOMMENDATION)


@pytest.mark.parametrize(
    ("spoil", "reason", "decided"),
    [
        pytest.param(
            cells({"question A": "", "decision": "A", "decided by": "Ana"}),
            "x001: the 'question' of A is empty",
            0,
            id="question A cleared",
        ),
        pytest.param(
            chair_fix_without_recommendation,
            "x001, recommended: the decision keeps the chair's fixed text, so the recommendation must stay",
            1,
            id="recommendation cleared",
        ),
        pytest.param(
            cells({"topic": "ibuprofen (CHEBI:5855)"}),
            "x001, topic: the question plans set this text, so it cannot change",
            0,
            id="topic edited",
        ),
    ],
)
def test_a_sheet_version_that_cannot_be_kept_is_refused(tmp_path, spoil, reason, decided):
    folder = make_folder(tmp_path)
    spoil(folder)
    jsonl = folder.jsonl.read_bytes()
    keys = Script("s", "j")
    valid, output = validate(folder, keys)
    assert (valid, keys.replies) == (True, [])
    refusal = f"the Sheet version can't be kept: {reason}"
    assert [
        line for line in output.splitlines() if line.startswith(("the Sheet", "Suggestion", "Chose"))
    ] == [
        refusal,
        "Suggestion: keep the JSONL version",
        refusal,
        "Chose the JSONL version of x001.",
    ]
    assert folder.jsonl.read_bytes() == jsonl
    assert validate(folder, interactive=False) == (True, MATCH.format(decided))


def test_enter_keeps_the_jsonl_when_the_sheet_version_cannot_be_kept(tmp_path):
    folder = make_folder(tmp_path)
    edit_sheet(folder, 2, {"question A": "", "decision": "A", "decided by": "Ana"})
    keys = Script("\r")
    valid, output = validate(folder, keys)
    assert (valid, keys.replies) == (True, [])
    assert "Suggestion: keep the JSONL version\n" in output
    assert decisions(folder) == [None, None, None]
    assert validate(folder, interactive=False) == (True, MATCH.format(0))
