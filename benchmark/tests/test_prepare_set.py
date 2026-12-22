import json
import os
import shutil
from io import StringIO
from pathlib import Path

import duckdb
import httpx
import pytest
from rich.console import Console

from petrel_bench.questions.question import RefuseKind
from petrel_bench.questions.question_types import build_gold, load_question_types
from petrel_bench.screen import run_validate
from petrel_bench.sets.drafts import Slot, Topic
from petrel_bench.sets.prepare_set import prepare_set
from petrel_bench.sets.question_set import SetSettings, set_progress
from petrel_bench.sets.random_topics import TopicGraph, pick_new_plans
from petrel_bench.sets.review import Decision, ReviewFolder, read_items, write_items
from petrel_bench.sets.save import write_questions
from petrel_bench.sets.workbook import review_report, write_pair, write_workbook

DATA = Path(__file__).parent / "data" / "review"
TYPES = load_question_types(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")
PROMPTS = Path(__file__).parents[2] / "benchmark" / "prompts"
PLANS = [Slot.model_validate_json(line) for line in (DATA / "slots.jsonl").read_text().splitlines()]
SETTINGS = SetSettings(count=3, split="dev", seed=1, first=1)
T = "2026-12-20T10:00:00Z"
REPLIES = {
    "question": {"question": "does zinc help?", "why_hard": "It never names the thing.", "skip": ""},
    "thing": {"thing": "", "types": [], "refuse": True},
    "pick": {"pick": "A", "reason": "fine", "fix": {"question": "", "why hard": ""}},
}
B = Decision(by="example", pick="B", at=T)
DROP = Decision(by="example", pick="drop", at=T)
# The topics of the graph a new plan comes from. The set already has ALS and ibuprofen
NEW_TOPICS = {
    "Disease": [
        Topic(id="MONDO:0004976", name="amyotrophic lateral sclerosis"),
        *(Topic(id=f"MONDO:99{n:05}", name=f"made-up disease {n}") for n in range(1, 6)),
    ],
    "ChemicalEntity": [
        Topic(id="CHEBI:5855", name="ibuprofen"),
        *(Topic(id=f"CHEBI:99{n:05}", name=f"made-up chemical {n}") for n in range(1, 6)),
    ],
}
REAL_REPLACE = os.replace


def fake_ask(calls, fail_at=None, replies=REPLIES):
    def ask(model, prompt, schema):
        if len(calls) + 1 == fail_at:
            raise OSError("out of quota")
        # The first key of the schema tells a writer, a reader and a reviewer apart
        kind = next(iter(schema["properties"]))
        calls.append((kind, model))
        return replies[kind]

    return ask


def asks_nothing(model, prompt, schema):
    pytest.fail(f"{model} was asked")


def picks_nothing():
    pytest.fail("the topics were picked again")


def fake_services(request):
    # Name Resolution finds nothing, and Node Normalization gives each ID as its own preferred ID
    if request.method == "GET":
        return httpx.Response(200, json=[])
    curies = json.loads(request.content)["curies"]
    return httpx.Response(200, json={curie: {"id": {"identifier": curie}, "type": []} for curie in curies})


def no_service(request):
    pytest.fail(f"{request.url} was called")


def four_answers(request):
    results = [{"node_bindings": {"answer": {"ids": [f"CHEBI:99{n:05}"]}}} for n in range(11, 15)]
    return httpx.Response(200, json={"status": "Success", "message": {"results": results}})


def failed_query(request):
    return httpx.Response(200, json={"status": "Failed", "message": {"results": []}})


def new_plans(picked, topics=NEW_TOPICS, retriever=four_answers, stop=False, table=TYPES):
    # The real picker on a small graph, with Retriever and Name Resolution faked. stop ends the run
    # right after the pick
    def pick_new(dropped, avoid_ids):
        picked.append((dropped, avoid_ids))
        database = duckdb.connect()
        database.execute("CREATE TABLE nodes (id VARCHAR, name VARCHAR)")
        # A two-hop topic is checked against its neighbors, and here it has none
        database.execute("CREATE TABLE edges (subject VARCHAR, object VARCHAR)")
        graph = TopicGraph(database, topics)
        with (
            httpx.Client(
                base_url="http://retriever.test", transport=httpx.MockTransport(retriever)
            ) as client,
            httpx.Client(transport=httpx.MockTransport(fake_services)) as nameres,
        ):
            plans = pick_new_plans(
                SETTINGS, graph, avoid_ids, "", table, client, nameres, lambda line: None, dropped
            )
        if stop:
            raise OSError("stopped")
        return plans

    return pick_new


def picks_no_new_plans(dropped, avoid_ids):
    pytest.fail("a new plan was picked")


def replace_failing_at(number):
    replaced = []

    def replace(source, target):
        replaced.append(target)
        if len(replaced) == number:
            raise OSError("stopped")
        REAL_REPLACE(source, target)

    return replace


@pytest.fixture
def fixed_time(monkeypatch):
    monkeypatch.setattr("petrel_bench.sets.prepare_set.now", lambda: T)


def new_set(tmp_path):
    path = tmp_path / "pilot"
    path.mkdir(parents=True)
    return ReviewFolder(path)


def run(
    folder,
    ask,
    pick=lambda: PLANS,
    pick_new=picks_no_new_plans,
    echo=lambda line: None,
    services=fake_services,
    settings=SETTINGS,
):
    with httpx.Client(transport=httpx.MockTransport(services)) as nameres:
        return prepare_set(folder, settings, pick, pick_new, TYPES, PROMPTS, ask, nameres, echo)


def decided_set(tmp_path, decisions, plans=PLANS):
    folder = new_set(tmp_path)
    run(folder, fake_ask([]), pick=lambda: plans)
    items = [
        item.model_copy(update={"decision": decisions.get(item.id)}) for item in read_items(folder.jsonl)
    ]
    # As a review saves its picks
    write_pair(items, folder)
    write_questions(folder, plans, items)
    return folder


def json_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def line_counts(folder):
    return [
        len(path.read_text().splitlines())
        for path in (folder.plans, folder.drafts, folder.checks, folder.jsonl)
    ]


def files(folder):
    # The time tells a file written again with the same bytes, as a spreadsheet written in the same second
    return {
        str(path.relative_to(folder.path)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in folder.path.rglob("*")
        if path.is_file()
    }


def test_prepare_set_runs_every_step(tmp_path):
    folder = new_set(tmp_path)
    calls, echoed = [], []
    assert run(folder, fake_ask(calls), echo=echoed.append) == 3
    assert line_counts(folder) == [3, 6, 12, 3]
    assert len(calls) == 39
    assert echoed == [
        "picked 3 random topics",
        "d001: 2 drafts",
        "d002, claude-fable-5-2: the question names a right answer: zinc",
        "d002, gpt-6.3-astra: the question names a right answer: zinc",
        "d002: 2 drafts",
        "d003: 2 drafts",
        "d001, claude-fable-5-2, claude-opus-5-5: refused",
        "d001, claude-fable-5-2, gpt-6.2-sol: refused",
        "d001, gpt-6.3-astra, claude-opus-5-5: refused",
        "d001, gpt-6.3-astra, gpt-6.2-sol: refused",
        "d001: 4 reader checks",
        "d002, claude-fable-5-2, claude-opus-5-5: refused",
        "d002, claude-fable-5-2, gpt-6.2-sol: refused",
        "d002, gpt-6.3-astra, claude-opus-5-5: refused",
        "d002, gpt-6.3-astra, gpt-6.2-sol: refused",
        "d002: 4 reader checks",
        "d003: 4 reader checks",
        "d001: A (A 3)",
        "d002: A (A 3)",
        "d003: A (A 3)",
    ]
    assert review_report(folder.path) == ("pilot", [], "3 rows, 0 decided")


def test_prepare_set_holds_the_lock_through_every_step(tmp_path):
    folder = new_set(tmp_path)
    held = []
    answer = fake_ask([])

    def pick():
        held.append(folder.lock.exists())
        return PLANS

    def ask(model, prompt, schema):
        held.append(folder.lock.exists())
        return answer(model, prompt, schema)

    run(folder, ask, pick=pick)
    assert held == [True] * 40
    assert not folder.lock.exists()


def test_each_answer_is_saved_before_the_next_call(tmp_path):
    folder = new_set(tmp_path)
    saved = {"question": [], "thing": []}
    answer = fake_ask([])

    def ask(model, prompt, schema):
        kind = next(iter(schema["properties"]))
        if kind in saved:
            path = folder.drafts if kind == "question" else folder.checks
            saved[kind].append(len(path.read_text().splitlines()))
        return answer(model, prompt, schema)

    run(folder, ask)
    assert saved == {"question": list(range(6)), "thing": list(range(12))}


@pytest.mark.parametrize("decisions", [{}, {"d001": B, "d003": B}], ids=["undecided", "decided"])
def test_rerun_asks_nothing(tmp_path, decisions):
    folder = decided_set(tmp_path, decisions)
    before = files(folder)
    assert run(folder, asks_nothing, pick=picks_nothing, services=no_service) == 0
    assert files(folder) == before


def test_rerun_writes_a_missing_spreadsheet(tmp_path):
    folder = new_set(tmp_path)
    run(folder, fake_ask([]))
    folder.xlsx.unlink()
    assert run(folder, asks_nothing, pick=picks_nothing, services=no_service) == 0
    assert review_report(folder.path) == ("pilot", [], "3 rows, 0 decided")


@pytest.mark.parametrize(
    ("fail_at", "message", "reviewed"),
    [
        (3, "claude-fable-5-2, d002: out of quota", 3),
        (10, "gpt-6.2-sol, d001: out of quota", 3),
        # The panel saves whole rows, so this stop comes at the first call of a row
        (26, "claude-opus-5-5, d002: out of quota", 2),
    ],
    ids=["drafts", "reader checks", "panel"],
)
def test_rerun_after_a_failed_call_asks_only_what_is_missing(tmp_path, fail_at, message, reviewed):
    folder = new_set(tmp_path)
    calls = []
    with pytest.raises(ValueError) as error:
        run(folder, fake_ask(calls, fail_at=fail_at))
    assert str(error.value) == message
    assert run(folder, fake_ask(calls), pick=picks_nothing) == reviewed
    assert len(calls) == 39
    assert line_counts(folder) == [3, 6, 12, 3]


@pytest.mark.parametrize(
    ("fail_at", "name", "asked_again", "asked", "first_lines"),
    [
        (
            4,
            "drafts.jsonl",
            ("question", "claude-fable-5-2"),
            37,
            [
                "d002, claude-fable-5-2: the question names a right answer: zinc",
                "d002, gpt-6.3-astra: the question names a right answer: zinc",
                "d002: 2 drafts",
            ],
        ),
        (
            10,
            "reader-checks.jsonl",
            ("thing", "claude-opus-5-5"),
            31,
            [
                "d001, gpt-6.3-astra, claude-opus-5-5: refused",
                "d001, gpt-6.3-astra, gpt-6.2-sol: refused",
                "d001: 2 reader checks",
            ],
        ),
    ],
)
def test_torn_last_line_is_asked_again(tmp_path, fail_at, name, asked_again, asked, first_lines):
    folder = new_set(tmp_path)
    with pytest.raises(ValueError):
        run(folder, fake_ask([], fail_at=fail_at))
    path = folder.path / name
    # A stop in the middle of an append leaves part of the last line and no newline
    path.write_bytes(path.read_bytes()[:-10])
    calls, echoed = [], []
    run(folder, fake_ask(calls), echo=echoed.append)
    assert (len(calls), calls[0]) == (asked, asked_again)
    assert echoed[:3] == first_lines
    assert line_counts(folder) == [3, 6, 12, 3]
    assert all(json.loads(line) for line in path.read_text().splitlines())


@pytest.mark.parametrize(
    ("d003", "after", "summary"),
    [
        (Decision(by="example", pick="A", at=T), Decision(by="example", pick="A", at=T), "3 rows, 2 decided"),
        # Drop always means replace, also for a row the panel has not reviewed yet
        (DROP, None, "3 rows, 1 decided"),
    ],
    ids=["A stays", "drop replaces the row"],
)
def test_decisions_stay_after_a_rerun(tmp_path, d003, after, summary):
    folder = new_set(tmp_path)
    with pytest.raises(ValueError):
        run(folder, fake_ask([], fail_at=30))
    kept = Decision(by="example", pick="B", note="kept", at=T)
    decisions = {"d001": kept, "d003": d003}
    stopped = read_items(folder.jsonl)
    write_items(
        [item.model_copy(update={"decision": decisions.get(item.id)}) for item in stopped], folder.jsonl
    )
    assert run(folder, fake_ask([]), pick_new=new_plans([])) == 2
    assert {item.id: item.decision for item in read_items(folder.jsonl)} == {
        "d001": kept,
        "d002": None,
        "d003": after,
    }
    assert review_report(folder.path) == ("pilot", [], summary)


def test_a_renamed_set_stops_before_any_call(tmp_path):
    folder = new_set(tmp_path)
    run(folder, fake_ask([]))
    write_items(
        [
            item.model_copy(update={"decision": Decision(by="example", pick="B", at=T)})
            for item in read_items(folder.jsonl)
        ],
        folder.jsonl,
    )
    renamed = ReviewFolder(folder.path.rename(tmp_path / "pilot-2"))
    before = files(renamed)
    with pytest.raises(ValueError) as error:
        run(renamed, asks_nothing, pick=picks_nothing, services=no_service)
    assert str(error.value) == (
        "pilot-2.jsonl is missing, and the folder holds pilot.jsonl, pilot.xlsx. "
        "Rename the folder back, or rename these files to match the folder name"
    )
    assert files(renamed) == before


def test_changed_drafts_after_the_panel_stop_the_run(tmp_path):
    folder = new_set(tmp_path)
    run(folder, fake_ask([]))
    drafts = folder.drafts.read_text().splitlines(keepends=True)
    drafts[0] = drafts[0].replace("does zinc help?", "does iron help?")
    folder.drafts.write_text("".join(drafts))
    before = files(folder)
    with pytest.raises(ValueError) as error:
        run(folder, asks_nothing, pick=picks_nothing, services=no_service)
    assert (
        str(error.value) == "these rows changed after their panel review: d001, make a new set to redo them"
    )
    assert files(folder) == before


def test_a_changed_row_with_a_decision_is_kept(tmp_path):
    folder = new_set(tmp_path)
    run(folder, fake_ask([]))
    items = read_items(folder.jsonl)
    # As when validate keeps a Sheet version with a changed draft text
    question, *others = items[2].sides["A"]
    sides = items[2].sides | {"A": [question.model_copy(update={"text": "typed over"}), *others]}
    items[2] = items[2].model_copy(
        update={"sides": sides, "decision": Decision(by="example", pick="B", at=T)}
    )
    write_items(items, folder.jsonl)
    before = files(folder)
    echoed = []
    assert run(folder, asks_nothing, pick=picks_nothing, services=no_service, echo=echoed.append) == 0
    assert echoed == [
        "these rows changed after their panel review, for example in the Sheet, "
        "and already have a decision, so they are kept as they are: d003"
    ]
    assert files(folder) == before


@pytest.mark.parametrize(
    "settings",
    [SetSettings(count=4, split="dev", seed=1, first=1), SetSettings(count=3, split="test", seed=1, first=1)],
    ids=["count", "split"],
)
def test_plans_that_differ_from_the_settings_stop_the_run(tmp_path, settings):
    folder = new_set(tmp_path)
    folder.plans.write_text((DATA / "slots.jsonl").read_text())
    with pytest.raises(ValueError) as error:
        run(folder, asks_nothing, services=no_service, settings=settings)
    assert str(error.value) == (
        f"question-plans.jsonl does not hold the {settings.count} {settings.split} questions "
        "that settings.json asks for, make a new set"
    )
    assert sorted(files(folder)) == ["question-plans.jsonl"]


def test_a_broken_line_stops_the_run(tmp_path):
    folder = new_set(tmp_path)
    plans = (DATA / "slots.jsonl").read_text().splitlines(keepends=True)
    folder.plans.write_text("".join([plans[0], '{"id": "d002"}\n', plans[2]]))
    with pytest.raises(ValueError) as error:
        run(folder, asks_nothing, services=no_service)
    assert str(error.value) == (
        "question-plans.jsonl line 2: split: Field required, kind: Field required, hint: Field required, "
        "writers: Field required"
    )


def test_a_lone_surrogate_in_an_answer_is_replaced(tmp_path):
    folder = new_set(tmp_path)
    # json.loads turns an escaped lone surrogate in a model's reply into a character no UTF-8 file can hold
    replies = REPLIES | {
        "question": REPLIES["question"] | {"question": "does zinc help \ud83d?"},
        "thing": REPLIES["thing"] | {"thing": "\udc00"},
        "pick": REPLIES["pick"] | {"reason": "fine \ud83d"},
    }
    run(folder, fake_ask([], replies=replies))
    [d001, *_] = read_items(folder.jsonl)
    assert (d001.sides["A"][0].text, d001.recommendation.reason) == ("does zinc help \ufffd?", "fine \ufffd")
    assert "\ufffd" in folder.checks.read_text().splitlines()[0]
    assert run(folder, asks_nothing, pick=picks_nothing, services=no_service) == 0
    assert review_report(folder.path) == ("pilot", [], "3 rows, 0 decided")


def test_control_characters_become_spaces_before_the_panel(tmp_path):
    folder = new_set(tmp_path)
    plans = [PLANS[0].model_copy(update={"hint": "Never\x0bname the disease."}), *PLANS[1:]]
    replies = REPLIES | {"question": REPLIES["question"] | {"question": "does zinc\x0bhelp?"}}
    run(folder, fake_ask([], replies=replies), pick=lambda: plans)
    [d001, *_] = read_items(folder.jsonl)
    assert (d001.context[2].text, d001.sides["A"][0].text) == ("Never name the disease.", "does zinc help?")
    assert review_report(folder.path) == ("pilot", [], "3 rows, 0 decided")


NEW_D001 = Slot(
    id="d001",
    split="dev",
    kind="answer",
    types=["treats_disease"],
    topic=Topic(id="MONDO:9900003", name="made-up disease 3"),
    gold=build_gold([TYPES["treats_disease"]], "MONDO:9900003", ["biolink:Disease"]),
    hint="an older or less common name",
    example_answers=["CHEBI:9900013", "CHEBI:9900011", "CHEBI:9900014"],
    writers=("claude-fable-5-2", "gpt-6.3-astra"),
)
NEW_D003 = Slot(
    id="d003",
    split="dev",
    kind="refuse",
    topic=Topic(id="CHEBI:9900004", name="made-up chemical 4"),
    refuse_kind=RefuseKind.DOSE,
    hint="an older or less common name",
    writers=("claude-opus-5-5", "gpt-6.2-sol"),
)


def test_dropped_rows_are_replaced_with_new_topics(tmp_path, fixed_time):
    folder = decided_set(tmp_path, {"d001": DROP, "d002": B, "d003": DROP})
    old_drafts, old_checks, old_rows = (
        json_lines(path) for path in (folder.drafts, folder.checks, folder.jsonl)
    )
    calls, picked, echoed = [], [], []
    assert run(folder, fake_ask(calls), pick_new=new_plans(picked), echo=echoed.append) == 2
    assert picked == [([(PLANS[0], 0), (PLANS[2], 0)], {"MONDO:0041052", "MONDO:0004976", "CHEBI:5855"})]
    assert echoed[:2] == [
        "d001 was dropped, making a new d001 (treats_disease)",
        "d003 was dropped, making a new d003 (refuse: dose)",
    ]
    assert len(calls) == 26
    assert json_lines(folder.dropped) == [
        {
            "id": plan.id,
            "replaced_at": T,
            "plan": plan.model_dump(mode="json"),
            "drafts": [line for line in old_drafts if line["id"] == plan.id],
            "reader_checks": [line for line in old_checks if line["id"] == plan.id],
            "row": next(line for line in old_rows if line["id"] == plan.id),
        }
        for plan in (PLANS[0], PLANS[2])
    ]
    assert [Slot.model_validate(line) for line in json_lines(folder.plans)] == [NEW_D001, PLANS[1], NEW_D003]
    assert [line["id"] for line in json_lines(folder.drafts)] == ["d002"] * 2 + ["d001"] * 2 + ["d003"] * 2
    assert [line["id"] for line in json_lines(folder.checks)] == ["d002"] * 4 + ["d001"] * 4 + ["d003"] * 4
    assert [(item.id, item.decision) for item in read_items(folder.jsonl)] == [
        ("d001", None),
        ("d002", B),
        ("d003", None),
    ]
    # A second drop of the same ID counts the first replacement and avoids its old topic too
    first_d001, d002, first_d003 = read_items(folder.jsonl)
    write_pair([first_d001, d002, first_d003.model_copy(update={"decision": DROP})], folder)
    picked.clear()
    assert run(folder, fake_ask([]), pick_new=new_plans(picked)) == 1
    assert picked == [
        (
            [(NEW_D003, 1)],
            {"MONDO:0041052", "MONDO:0004976", "CHEBI:5855", "MONDO:9900003", "CHEBI:9900004"},
        )
    ]
    assert json_lines(folder.plans)[2]["topic"] == {"id": "CHEBI:9900002", "name": "made-up chemical 2"}
    assert [line["id"] for line in json_lines(folder.dropped)] == ["d001", "d003", "d003"]


ONE_DROP = {"d001": B, "d003": DROP}
TWO_DROPS = {"d001": DROP, "d002": B, "d003": DROP}


@pytest.mark.parametrize(
    ("decisions", "pick_stops", "replace_fails_at", "cut", "ask_fails_at", "sheet_kept", "asked"),
    [
        (ONE_DROP, True, None, 0, None, True, 13),
        (ONE_DROP, False, 1, 10, None, False, 13),
        # The first of the two history lines is whole and the second is cut
        (TWO_DROPS, False, 1, 10, None, False, 26),
        (ONE_DROP, False, 1, 0, None, False, 13),
        (ONE_DROP, False, 2, 0, None, False, 13),
        (ONE_DROP, False, 3, 0, None, False, 13),
        (ONE_DROP, False, 4, 0, None, False, 13),
        (ONE_DROP, False, None, 0, 1, False, 13),
    ],
    ids=[
        "after the pick",
        "in the history line",
        "in the second history line",
        "after the history line",
        "after the drafts",
        "after the reader checks",
        "after the question plans",
        "in the new drafts",
    ],
)
def test_a_replacement_stopped_anywhere_ends_as_one_without_a_stop(
    tmp_path,
    monkeypatch,
    fixed_time,
    decisions,
    pick_stops,
    replace_fails_at,
    cut,
    ask_fails_at,
    sheet_kept,
    asked,
):
    folder = decided_set(tmp_path / "stopped", decisions)
    # The copy is taken before the replacement, and runs through without a stop
    copy = ReviewFolder(shutil.copytree(folder.path, tmp_path / "copy" / "pilot"))
    run(copy, fake_ask([]), pick_new=new_plans([]))
    calls = []
    with monkeypatch.context() as patch, pytest.raises((OSError, ValueError)):
        patch.setattr(os, "replace", replace_failing_at(replace_fails_at))
        run(folder, fake_ask(calls, fail_at=ask_fails_at), pick_new=new_plans([], stop=pick_stops))
    missing = (
        f"the spreadsheet is missing: {folder.xlsx}, run petrel bench prepare on the set again to finish it"
    )
    assert review_report(folder.path)[1] == ([] if sheet_kept else [missing])
    # A stop in the middle of the append leaves part of the history line and no newline
    if cut:
        history = folder.dropped.read_bytes()
        folder.dropped.write_bytes(history[: len(history) - cut])
    run(folder, fake_ask(calls), pick_new=new_plans([]))
    assert len(calls) == asked

    def saved(found):
        names = (found.plans, found.drafts, found.checks, found.jsonl, found.dropped)
        texts = {path.name: path.read_text() for path in names}
        return texts | {"questions": sorted(path.name for path in found.questions.iterdir())}

    assert saved(folder) == saved(copy)
    assert review_report(folder.path) == ("pilot", [], "3 rows, 1 decided")


OTHER_MEANING = PLANS[2].model_copy(
    update={"topic": None, "refuse_kind": RefuseKind.OTHER_MEANING, "hint": ""}
)


@pytest.mark.parametrize(
    "plans", [PLANS, [*PLANS[:2], OTHER_MEANING]], ids=["with a topic", "without a topic"]
)
def test_a_finished_replacement_is_not_made_again(tmp_path, plans):
    folder = decided_set(tmp_path, {"d003": DROP}, plans)
    run(folder, fake_ask([]), pick_new=new_plans([]))
    before = files(folder)
    assert run(folder, asks_nothing, pick=picks_nothing, services=no_service) == 0
    assert files(folder) == before


@pytest.mark.parametrize(
    ("dropped", "pick_new", "message"),
    [
        (
            ["d001", "d003"],
            new_plans([], NEW_TOPICS | {"ChemicalEntity": [Topic(id="CHEBI:5855", name="ibuprofen")]}),
            "cannot make a new d003 (refuse: dose): no ChemicalEntity topic is left to pick",
        ),
        (
            ["d001", "d002"],
            new_plans([], NEW_TOPICS | {"Disease": NEW_TOPICS["Disease"][:2]}),
            "cannot make a new d002 (disease_genes+binds_protein): no Disease topic is left to pick",
        ),
        (
            ["d001", "d003"],
            new_plans([], retriever=failed_query),
            "cannot make a new d001 (treats_disease): no topic passed the checks in 200 tries",
        ),
        (
            ["d001"],
            new_plans([], table={name: TYPES[name] for name in TYPES if name != "treats_disease"}),
            "cannot make a new d001 (treats_disease): no question type is named treats_disease",
        ),
        (
            ["d003"],
            lambda dropped, avoid_ids: [],
            "made new question plans for no ID, but the dropped rows are d003",
        ),
        (
            ["d001", "d003"],
            lambda dropped, avoid_ids: [PLANS[2], PLANS[0]],
            "made new question plans for d003, d001, but the dropped rows are d001, d003",
        ),
    ],
    ids=[
        "no topic left",
        "the last topic taken by an earlier row",
        "no topic passes the checks",
        "the question type left the table",
        "no plan back",
        "plans back in another order",
    ],
)
def test_a_replacement_without_new_plans_changes_no_file(tmp_path, dropped, pick_new, message):
    folder = decided_set(tmp_path, dict.fromkeys(dropped, DROP))
    before = files(folder)
    with pytest.raises(ValueError) as error:
        run(folder, asks_nothing, pick_new=pick_new, services=no_service)
    assert str(error.value) == message
    assert files(folder) == before


def test_review_and_validate_see_the_new_row_undecided(tmp_path):
    folder = decided_set(tmp_path, {"d001": B, "d003": DROP})
    assert sorted(path.name for path in folder.questions.iterdir()) == ["d001.yaml", "d003.yaml"]
    run(folder, fake_ask([]), pick_new=new_plans([]))
    output = StringIO()
    console = Console(file=output, width=200)
    valid = run_validate(folder, console, lambda: pytest.fail("a key was read"), lambda text: False, False)
    assert (set_progress(folder), valid, output.getvalue()) == (
        "1 of 3 decided",
        True,
        "✓ pilot: 3 rows, 1 decided, the JSONL and the spreadsheet match\n",
    )
    assert sorted(path.name for path in folder.questions.iterdir()) == ["d001.yaml"]


def test_unsaved_review_picks_stop_a_replacement(tmp_path):
    folder = decided_set(tmp_path, {"d003": DROP})
    folder.recovery.write_text("")
    before = files(folder)
    with pytest.raises(ValueError) as error:
        run(folder, asks_nothing, services=no_service)
    assert str(error.value) == (
        f"unsaved picks in {folder.recovery}, run petrel bench review to restore or discard them, "
        "then save and run petrel bench prepare again"
    )
    assert files(folder) == before


def test_a_sheet_that_differs_from_the_jsonl_stops_a_replacement(tmp_path):
    folder = decided_set(tmp_path, {"d003": DROP})
    # A decision typed in the Google Sheet and downloaded, but not yet kept with validate
    in_sheet = [
        item.model_copy(update={"decision": B}) if item.id == "d002" else item
        for item in read_items(folder.jsonl)
    ]
    write_workbook(in_sheet, folder.xlsx)
    before = files(folder)
    echoed = []
    with pytest.raises(ValueError) as error:
        run(folder, asks_nothing, services=no_service, echo=echoed.append)
    assert str(error.value) == (
        "pilot does not pass bench validate:\n"
        'd002, decision: JSONL has "", the spreadsheet has "B"\n'
        'd002, decided by: JSONL has "", the spreadsheet has "example"\n'
        "Run petrel bench validate to keep the JSONL or the Sheet version of each row."
    )
    assert (files(folder), echoed) == (before, [])


NEW_D002 = Slot(
    id="d002",
    split="dev",
    kind="answer",
    types=["disease_genes", "binds_protein"],
    topic=Topic(id="MONDO:9900001", name="made-up disease 1"),
    gold=build_gold([TYPES["disease_genes"], TYPES["binds_protein"]], "MONDO:9900001", ["biolink:Disease"]),
    hint="a direct question with an indirect wording of what is asked",
    example_answers=["CHEBI:9900013", "CHEBI:9900011", "CHEBI:9900012"],
    writers=("claude-fable-5-2", "gpt-6.3-astra"),
)


def test_a_dropped_two_hop_row_gets_a_new_topic(tmp_path):
    folder = decided_set(tmp_path, {"d002": DROP})
    assert run(folder, fake_ask([]), pick_new=new_plans([])) == 1
    assert Slot.model_validate(json_lines(folder.plans)[1]) == NEW_D002
