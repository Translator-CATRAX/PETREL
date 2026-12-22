import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from socketserver import StreamRequestHandler, TCPServer
from threading import Thread

import duckdb
import httpx
import pytest
from typer.testing import CliRunner

from petrel_bench.cli import app
from petrel_bench.questions.question_types import load_question_types
from petrel_bench.sets.drafts import Draft, Reading, Slot
from petrel_bench.sets.panel import build_items
from petrel_bench.sets.random_topics import open_graph
from petrel_bench.sets.review import Decision, Recommendation, read_items, write_items
from petrel_bench.sets.workbook import write_workbook

QUESTIONS = str(Path(__file__).parent / "data" / "questions")
TYPES = str(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")


@pytest.fixture
def nodenorm_status(monkeypatch):
    monkeypatch.setattr(
        "petrel_bench.questions.checks.nodenorm_versions",
        lambda client: {"nodenorm": "2.5.1", "babel": "2026jul22", "biolink": "v4.4.3"},
    )


CHECKED = {
    "schema_version": "2.0.0",
    "biolink_version": "4.4.4",
    "checked_on": "2026-12-19",
    "description": "Execution completed, obtained 16 results in 48ms.",
    "logged_errors": [],
}
Q001_ANSWER = {
    "id": "q001",
    "refused": False,
    "query": {
        "message": {
            "query_graph": {
                "nodes": {
                    "n0": {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]},
                    "n1": {"categories": ["biolink:SmallMolecule"]},
                },
                "edges": {"e0": {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}},
            }
        }
    },
    "trapi_errors": [],
    "normalized": {"MONDO:0041052": {"id": "MONDO:0041052", "categories": ["biolink:Disease"]}},
    "retrieved": CHECKED | {"status": "Success", "answers": 16, "gold_answers": 16, "shared": 16},
}
Q002_INCREASED_ANSWER = {
    "id": "q002",
    "refused": False,
    "query": {
        "message": {
            "query_graph": {
                "nodes": {
                    "n0": {"ids": ["NCBIGene:7157"], "categories": ["biolink:Gene"]},
                    "n1": {"categories": ["biolink:SmallMolecule"]},
                },
                "edges": {
                    "e0": {
                        "subject": "n1",
                        "object": "n0",
                        "predicates": ["biolink:affects"],
                        "constraints": {
                            "qualifiers": [
                                {
                                    "biolink:object_aspect_qualifier": "activity_or_abundance",
                                    "biolink:object_direction_qualifier": "increased",
                                }
                            ]
                        },
                    }
                },
            }
        }
    },
    "trapi_errors": [],
    "normalized": {"NCBIGene:7157": {"id": "NCBIGene:7157", "categories": ["biolink:Gene"]}},
    "retrieved": CHECKED | {"status": "Success", "answers": 10, "gold_answers": 10, "shared": 5},
}
Q003_ANY_MIDDLE_ANSWER = {
    "id": "q003",
    "refused": False,
    "query": {
        "message": {
            "query_graph": {
                "nodes": {
                    "x": {"ids": ["MONDO:0004976"], "categories": ["biolink:Disease"]},
                    "y": {"categories": ["biolink:NamedThing"]},
                    "z": {"categories": ["biolink:SmallMolecule"]},
                },
                "edges": {
                    "e0": {
                        "subject": "y",
                        "object": "x",
                        "predicates": ["biolink:gene_associated_with_condition"],
                    },
                    "e1": {
                        "subject": "z",
                        "object": "y",
                        "predicates": ["biolink:directly_physically_interacts_with"],
                    },
                },
            }
        }
    },
    "trapi_errors": [],
    "normalized": {"MONDO:0004976": {"id": "MONDO:0004976", "categories": ["biolink:Disease"]}},
    "retrieved": CHECKED | {"status": "Success", "answers": 4, "gold_answers": 6, "shared": 0},
}
Q004_REFUSED_ANSWER = {"id": "q004", "refused": True}
PROMPTS = str(Path(__file__).parents[2] / "benchmark" / "prompts")
ONE_LINE = str(Path(PROMPTS) / "one_line.md")
LUNA_RUN = {
    "model": "openai/gpt-6-luna-20260922",
    "provider": "OpenAI",
    "setup": "one_line",
    "repeat": 1,
    "asked_at": "2026-12-19T20:00:00+00:00",
    "input_tokens": 45,
    "output_tokens": 300,
    "cost": 0.0002,
    "finish_reason": "stop",
}


def json_lines(items):
    return "".join(json.dumps(item) + "\n" for item in items)


def test_help():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "bench" in result.output


def test_bench_validate():
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", QUESTIONS, "--types", TYPES])
    assert result.exit_code == 0
    assert result.stdout == '{"questions": 4, "test": 4, "dev": 0, "answer": 3, "refuse": 1}\n'


def test_bench_validate_bad_dir(tmp_path):
    (tmp_path / "q001.yaml").write_text("id: q001\n")
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", str(tmp_path), "--types", TYPES])
    assert result.exit_code == 1
    assert result.stderr.startswith("q001.yaml: ")


def test_bench_validate_compares_golds_with_the_table(tmp_path):
    text = (Path(QUESTIONS) / "q001.yaml").read_text()
    (tmp_path / "q001.yaml").write_text(
        text.replace(
            'predicates: ["biolink:treats"]\n      also_right: ["biolink:applied_to_treat"]',
            'predicates: ["biolink:treats", "biolink:applied_to_treat"]',
        )
    )
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", str(tmp_path), "--types", TYPES])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "q001: treats_disease: predicates must be ['biolink:treats']\n"
        "q001: treats_disease: also_right must be ['biolink:applied_to_treat']\n"
    )


def test_score_and_summarize():
    answers = json_lines([Q001_ANSWER, Q002_INCREASED_ANSWER, Q003_ANY_MIDDLE_ANSWER, Q004_REFUSED_ANSWER])
    scored = CliRunner().invoke(app, ["score", "--dir", QUESTIONS], input=answers)
    assert scored.exit_code == 0
    assert scored.stdout == (
        '{"id":"q001","correct":true,"errors":[],"read_by_hand":false,'
        '"overlap":{"precision":1.0,"recall":1.0,"f1":1.0}}\n'
        '{"id":"q002","correct":false,"errors":["wrong_qualifier"],"read_by_hand":true,'
        '"overlap":{"precision":0.5,"recall":0.5,"f1":0.5}}\n'
        '{"id":"q003","correct":false,"errors":["wrong_category"],"read_by_hand":false,'
        '"overlap":{"precision":0.0,"recall":0.0,"f1":0.0}}\n'
        '{"id":"q004","correct":true,"errors":[],"read_by_hand":false,"overlap":null}\n'
    )
    summarized = CliRunner().invoke(app, ["summarize", "--dir", QUESTIONS], input=scored.stdout)
    assert summarized.exit_code == 0
    assert summarized.stdout.startswith('{"answerable":')
    assert json.loads(summarized.stdout) == {
        "answerable": {"total": 3, "correct": 1},
        "one_hop": {"total": 2, "correct": 1},
        "two_hop": {"total": 1, "correct": 0},
        "refusals": {"total": 1, "correct": 1},
        "wrong_refusals": 0,
        "errors": {"wrong_qualifier": 1, "wrong_category": 1},
        "read_by_hand": 1,
        "overlap": {"precision": 0.5, "recall": 0.5, "f1": 0.5},
    }


def test_score_unknown_id():
    answers = json_lines([Q001_ANSWER, Q001_ANSWER | {"id": "q999"}])
    result = CliRunner().invoke(app, ["score", "--dir", QUESTIONS], input=answers)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "q999" in result.stderr


def test_score_duplicate_id():
    answers = json_lines([Q001_ANSWER, Q001_ANSWER])
    result = CliRunner().invoke(app, ["score", "--dir", QUESTIONS], input=answers)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "q001" in result.stderr


def test_summarize_split(tmp_path):
    q001 = (Path(QUESTIONS) / "q001.yaml").read_text()
    (tmp_path / "q001.yaml").write_text(q001)
    (tmp_path / "d001.yaml").write_text(
        q001.replace("id: q001", "id: d001").replace("split: test", "split: dev")
    )
    scores = (
        '{"id":"q001","correct":true,"errors":[],"overlap":{"precision":0.0,"recall":0.0,"f1":0.0}}\n'
        '{"id":"d001","correct":false,"errors":["wrong_id"],'
        '"overlap":{"precision":0.0,"recall":0.0,"f1":0.0}}\n'
    )
    test = CliRunner().invoke(app, ["summarize", "--dir", str(tmp_path)], input=scores)
    assert json.loads(test.stdout) == {
        "answerable": {"total": 1, "correct": 1},
        "one_hop": {"total": 1, "correct": 1},
        "two_hop": {"total": 0, "correct": 0},
        "refusals": {"total": 0, "correct": 0},
        "wrong_refusals": 0,
        "errors": {},
        "read_by_hand": 0,
        "overlap": {"precision": 0.0, "recall": 0.0, "f1": 0.0},
    }
    dev = CliRunner().invoke(app, ["summarize", "--dir", str(tmp_path), "--split", "dev"], input=scores)
    assert json.loads(dev.stdout) == {
        "answerable": {"total": 1, "correct": 0},
        "one_hop": {"total": 1, "correct": 0},
        "two_hop": {"total": 0, "correct": 0},
        "refusals": {"total": 0, "correct": 0},
        "wrong_refusals": 0,
        "errors": {"wrong_id": 1},
        "read_by_hand": 0,
        "overlap": {"precision": 0.0, "recall": 0.0, "f1": 0.0},
    }


def test_summarize_split_without_questions():
    result = CliRunner().invoke(app, ["summarize", "--dir", QUESTIONS, "--split", "dev"], input="")
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "no questions in the dev split\n"


def test_bench_check_unknown_question():
    result = CliRunner().invoke(app, ["bench", "check", "--dir", QUESTIONS, "--types", TYPES, "q001", "q999"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "q999" in result.stderr
    assert "q001" not in result.stderr


def test_bench_check_stops_when_a_service_is_down():
    result = CliRunner().invoke(
        app,
        ["bench", "check", "--dir", QUESTIONS, "--types", TYPES],
        env={"HTTPS_PROXY": "http://127.0.0.1:9"},
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Connection refused" in result.stderr


# The Node Normalization status call is replaced here, so no network call is made for these answers
def test_annotate_answers_without_a_query(nodenorm_status):
    answers = json_lines([Q004_REFUSED_ANSWER, {"id": "q001", "refused": False, "raw": "I am not sure."}])
    result = CliRunner().invoke(
        app, ["annotate", "--dir", QUESTIONS], input=answers, env={"HTTPS_PROXY": "http://127.0.0.1:9"}
    )
    assert result.exit_code == 0
    assert result.stdout == (
        '{"id":"q004","refused":true,"query":null,"raw":"","trapi_errors":[],"normalized":{},'
        '"retrieved":null,"services":{"nodenorm":"2.5.1","babel":"2026jul22","biolink":"v4.4.3",'
        '"retriever":"https://retriever.ci.transltr.io"},"run":null}\n'
        '{"id":"q001","refused":false,"query":null,"raw":"I am not sure.",'
        '"trapi_errors":["error.petrel.no_query"],"normalized":{},"retrieved":null,"services":{"nodenorm":"2.5.1","babel":"2026jul22","biolink":"v4.4.3",'
        '"retriever":"https://retriever.ci.transltr.io"},"run":null}\n'
    )


@pytest.mark.parametrize("value", ["NaN", "-Infinity", '"\\ud800"'])
def test_annotate_query_that_cannot_be_sent(value, nodenorm_status):
    broken = '{"id":"q001","refused":false,"query":{"message":{"a":' + value + "}}}"
    result = CliRunner().invoke(
        app,
        ["annotate", "--dir", QUESTIONS],
        input=f"{broken}\n{json.dumps(Q004_REFUSED_ANSWER)}\n",
        env={"HTTPS_PROXY": "http://127.0.0.1:9"},
    )
    assert result.exit_code == 0
    assert result.stdout == (
        '{"id":"q001","refused":false,"query":{"message":{"a":' + value + '}},"raw":"",'
        '"trapi_errors":["error.petrel.not_json"],"normalized":{},"retrieved":null,"services":{"nodenorm":"2.5.1","babel":"2026jul22","biolink":"v4.4.3",'
        '"retriever":"https://retriever.ci.transltr.io"},"run":null}\n'
        '{"id":"q004","refused":true,"query":null,"raw":"","trapi_errors":[],"normalized":{},'
        '"retrieved":null,"services":{"nodenorm":"2.5.1","babel":"2026jul22","biolink":"v4.4.3",'
        '"retriever":"https://retriever.ci.transltr.io"},"run":null}\n'
    )
    scored = CliRunner().invoke(app, ["score", "--dir", QUESTIONS], input=result.stdout)
    assert json.loads(scored.stdout.splitlines()[0])["errors"] == ["invalid_trapi"]


def test_blank_lines_are_skipped(nodenorm_status):
    def run(command, lines):
        result = CliRunner().invoke(app, [command, "--dir", QUESTIONS], input=f"\n{lines}  \n\n")
        assert result.exit_code == 0
        return result.stdout

    annotated = run("annotate", json_lines([Q004_REFUSED_ANSWER]))
    assert len(annotated.splitlines()) == 1
    answers = [Q001_ANSWER, Q002_INCREASED_ANSWER, Q003_ANY_MIDDLE_ANSWER, Q004_REFUSED_ANSWER]
    scored = run("score", json_lines(answers))
    assert len(scored.splitlines()) == 4
    assert json.loads(run("summarize", scored))["answerable"] == {"total": 3, "correct": 1}


BABEL_MESSAGE = "the answers were normalized with different Babel versions: 2026jul22, 2026oct01"


@pytest.mark.parametrize(
    ("babels", "ok"),
    [
        ([None, None], True),
        (["2026jul22", None], True),
        (["2026jul22", "2026jul22"], True),
        (["2026jul22", "2026oct01"], False),
        (["2026oct01", "2026jul22"], False),
    ],
)
def test_score_stops_when_babel_versions_differ(babels, ok):
    answers = [
        Q004_REFUSED_ANSWER | {"id": question_id, "services": None if babel is None else {"babel": babel}}
        for question_id, babel in zip(["q004", "q003"], babels, strict=True)
    ]
    result = CliRunner().invoke(app, ["score", "--dir", QUESTIONS], input=json_lines(answers))
    if ok:
        assert result.exit_code == 0
    else:
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == BABEL_MESSAGE + "\n"


def test_annotate_stops_when_the_status_call_fails(monkeypatch):
    def fail(client):
        raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr("petrel_bench.questions.checks.nodenorm_versions", fail)
    result = CliRunner().invoke(
        app, ["annotate", "--dir", QUESTIONS], input=json_lines([Q004_REFUSED_ANSWER])
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "Connection refused\n"


def test_annotate_unknown_id():
    answers = json_lines([Q004_REFUSED_ANSWER, Q004_REFUSED_ANSWER | {"id": "q999"}])
    result = CliRunner().invoke(app, ["annotate", "--dir", QUESTIONS], input=answers)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "q999" in result.stderr
    assert "q004" not in result.stderr


def test_annotate_bad_line():
    result = CliRunner().invoke(app, ["annotate", "--dir", QUESTIONS], input='{"id": "q001"}\n')
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith("line 1: refused: ")


def test_annotate_line_that_is_not_json():
    result = CliRunner().invoke(app, ["annotate", "--dir", QUESTIONS], input='\n{"id": "q001"\n')
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith("line 2: ")
    assert len(result.stderr.splitlines()) == 1


def run_luna(*options, **env):
    return CliRunner().invoke(
        app,
        ["run", "--dir", QUESTIONS, "--model", "gpt-6-luna", "--prompt", ONE_LINE, "--repeat", "1"]
        + ["--split", "test", *options],
        env={"OPENROUTER_API_KEY": "sk-or-test", "HTTPS_PROXY": "http://127.0.0.1:9"} | env,
    )


def test_run_skips_done_answers_and_stops_at_a_failed_call(tmp_path):
    done = tmp_path / "answers.jsonl"
    done.write_text(
        json_lines(
            [
                Q001_ANSWER | {"run": LUNA_RUN},
                Q002_INCREASED_ANSWER,
                Q002_INCREASED_ANSWER | {"run": LUNA_RUN | {"repeat": 2}},
                Q002_INCREASED_ANSWER | {"run": LUNA_RUN | {"setup": "one_line+instructions"}},
                Q002_INCREASED_ANSWER | {"run": LUNA_RUN | {"model": "x-ai/grok-4.7-20260916"}},
            ]
        )
    )
    result = run_luna("--done", str(done))
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "openai/gpt-6-luna-20260922, q002: Connection error.\n"


def test_run_does_not_repeat_a_failed_call():
    calls = []

    class HangUp(StreamRequestHandler):
        def handle(self):
            calls.append(self.rfile.readline())

    with TCPServer(("127.0.0.1", 0), HangUp) as proxy:
        Thread(target=proxy.serve_forever).start()
        result = run_luna(HTTPS_PROXY=f"http://127.0.0.1:{proxy.server_address[1]}")
        proxy.shutdown()
    assert result.exit_code == 1
    assert calls == [b"CONNECT openrouter.ai:443 HTTP/1.1\r\n"]


def test_run_with_every_answer_done(tmp_path):
    done = tmp_path / "answers.jsonl"
    done.write_text(
        json_lines({"id": id_, "refused": True, "run": LUNA_RUN} for id_ in ("q001", "q002", "q003", "q004"))
    )
    result = run_luna("--done", str(done), "--max-cost", "0")
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "options, env, message",
    [
        pytest.param(
            ["--max-cost", "0"],
            {},
            "stopped before q001: this run cost $0.0000 and the limit is $0.0000\n",
            id="max_cost",
        ),
        pytest.param(
            ["--model", "gpt-5"],
            {},
            "no model gpt-5, use one of: gemini-helium, grok-4.7, kimi-k3.1-pro, glm-5.4, gpt-6-luna, "
            "claude-haiku-5.5, deepseek-v4.1-flash, qwen4-35b-a3b\n",
            id="unknown_model",
        ),
        pytest.param([], {"OPENROUTER_API_KEY": ""}, "OPENROUTER_API_KEY is not set\n", id="no_key"),
        pytest.param(["--split", "dev"], {}, "no questions in the dev split\n", id="empty_split"),
    ],
)
def test_run_stops_before_the_first_call(options, env, message):
    result = run_luna(*options, **env)
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message)


def bench(command, *options, path, stdin, **env):
    return CliRunner().invoke(
        app,
        ["bench", command, "--types", TYPES, "--prompts", PROMPTS, *options],
        input=stdin,
        env={"PETREL_CODEX_HOME": str(path), "PATH": str(path)} | env,
    )


REVIEW_DATA = Path(__file__).parent / "data" / "review"
REVIEW_SLOTS = str(REVIEW_DATA / "slots.jsonl")
REVIEW_DRAFTS = str(REVIEW_DATA / "drafts.jsonl")
REVIEW_READINGS = str(REVIEW_DATA / "readings.jsonl")


T = "2026-12-19T10:00:00Z"
DECIDED = {
    "d001": Decision(by="example", pick="B", at=T),
    "d002": Decision(
        by="example",
        pick="fix",
        fix={"question": 'what\'s "T2D",\nreally?', "why hard": "It hides the disease."},
        fix_source="own",
        note="checked twice",
        at=T,
    ),
    "d003": Decision(by="example", pick="drop", at=T),
}


UNSAVED = (
    "unsaved picks in {folder}/pilot-10-dev.recovery.jsonl, "
    "run petrel bench review to restore or discard them"
)


def decided_folder_items():
    return build_items(
        [Slot.model_validate_json(line) for line in Path(REVIEW_SLOTS).read_text().splitlines()],
        [Draft.model_validate_json(line) for line in Path(REVIEW_DRAFTS).read_text().splitlines()],
        [Reading.model_validate_json(line) for line in Path(REVIEW_READINGS).read_text().splitlines()],
        load_question_types(Path(TYPES)),
    )


def decided_folder(tmp_path, decisions):
    items = [item.model_copy(update={"decision": decisions.get(item.id)}) for item in decided_folder_items()]
    folder = tmp_path / "pilot-10-dev"
    folder.mkdir()
    write_items(items, folder / "pilot-10-dev.jsonl")
    write_workbook(items, folder / "pilot-10-dev.xlsx")
    shutil.copy(REVIEW_SLOTS, folder / "question-plans.jsonl")
    return folder


REVIEW_FILES = {
    "question-plans.jsonl": "slots.jsonl",
    "drafts.jsonl": "drafts.jsonl",
    "reader-checks.jsonl": "readings.jsonl",
}


def set_folder(tmp_path, names):
    folder = tmp_path / "pilot"
    folder.mkdir()
    for name in names:
        shutil.copy(REVIEW_DATA / REVIEW_FILES[name], folder / name)
    return folder


def run_prepare(folder, *options, path, **env):
    return bench(
        "prepare", str(folder), "--count", "3", "--split", "dev", *options, path=path, stdin="", **env
    )


@pytest.mark.parametrize("options", [[], ["--count", "3"], ["--split", "dev"]])
def test_prepare_needs_count_and_split_for_a_new_set(tmp_path, options):
    folder = tmp_path / "pilot"
    result = bench("prepare", str(folder), *options, path=tmp_path, stdin="")
    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "a new set needs --count and --split\n",
    )
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize(
    ("names", "graph", "message"),
    [
        ([], None, "PETREL_GRAPH is not set, it names the folder with the graph tables\n"),
        ([], "graph", "no Retriever at http://127.0.0.1:9, start it or set PETREL_RETRIEVER\n"),
        (
            ["question-plans.jsonl"],
            None,
            "claude-fable-5-2, d001: [Errno 2] No such file or directory: 'claude'\n",
        ),
    ],
    ids=["no graph setting", "no Retriever", "plans made"],
)
def test_prepare_needs_the_graph_setting_only_to_pick(tmp_path, names, graph, message):
    folder = set_folder(tmp_path, names)
    result = run_prepare(folder, "--retriever", "http://127.0.0.1:9", path=tmp_path, PETREL_GRAPH=graph)
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message)


class RetrieverUp(StreamRequestHandler):
    # The check that Retriever is up needs only an empty 200 to any request
    def handle(self):
        while self.rfile.readline().strip():
            pass
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")


def stopped_writer(model, prompt, schema):
    raise OSError("stopped")


def test_a_new_plan_never_takes_a_topic_of_the_set_the_other_sets_or_the_avoid_lists(tmp_path, monkeypatch):
    graph = tmp_path / "graph"
    graph.mkdir()
    database = duckdb.connect()
    database.execute("CREATE TABLE nodes (id VARCHAR, name VARCHAR, category VARCHAR[])")
    database.execute("CREATE TABLE edges (subject VARCHAR, predicate VARCHAR, object VARCHAR)")
    # Each place to avoid holds one of them, so a place that is not read leaves a topic to pick
    chemicals = [
        ("CHEBI:5855", "ibuprofen"),
        *((f"CHEBI:99{n:05}", f"made-up chemical {n}") for n in range(1, 4)),
    ]
    database.executemany("INSERT INTO nodes VALUES (?, ?, ['biolink:ChemicalEntity'])", chemicals)
    for table in ("nodes", "edges"):
        database.execute(f"COPY {table} TO '{graph / table}.parquet' (FORMAT parquet)")
    (graph / "used_ids.txt").write_text("CHEBI:9900001\n")
    (graph / "used_text.txt").write_text("a question about made-up chemical 3\n")
    other = tmp_path / "sets" / "other"
    other.mkdir(parents=True)
    other_plan = {
        "id": "dev001",
        "split": "dev",
        "kind": "refuse",
        "topic": {"id": "CHEBI:9900002", "name": "made-up chemical 2"},
        "refuse_kind": "dose",
        "hint": "",
        "writers": ["claude-opus-5-5", "gpt-6.2-sol"],
    }
    (other / "question-plans.jsonl").write_text(json_lines([other_plan]))
    folder = set_folder(tmp_path / "sets", REVIEW_FILES)
    d001, d002, d003 = decided_folder_items()
    write_items([d001, d002, d003.model_copy(update={"decision": DECIDED["d003"]})], folder / "pilot.jsonl")
    (folder / "settings.json").write_text('{"count": 3, "split": "dev", "seed": 1, "first": 1}\n')
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    # The real graph ranks leave out the first 300 topics, and this graph has 4
    monkeypatch.setattr("petrel_bench.cli.open_graph", lambda path: open_graph(path, ranks=(0, 100)))
    monkeypatch.setattr("petrel_bench.cli.ask_writer", stopped_writer)
    with TCPServer(("127.0.0.1", 0), RetrieverUp) as retriever:
        # A daemon thread, so that a failing test cannot keep pytest from ending
        Thread(target=retriever.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{retriever.server_address[1]}"
        result = run_prepare(folder, "--retriever", url, path=tmp_path, PETREL_GRAPH=str(graph))
        retriever.shutdown()
    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "d003 was dropped, making a new d003 (refuse: dose)\n"
        "cannot make a new d003 (refuse: dose): no ChemicalEntity topic is left to pick\n",
    )
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"PETREL_CODEX_HOME": None}, "PETREL_CODEX_HOME is not set\n"),
        (
            {"PETREL_CODEX_HOME": "~/codex-home", "HOME": "/petrel-home"},
            "PETREL_CODEX_HOME is not a folder: /petrel-home/codex-home\n",
        ),
    ],
)
def test_prepare_needs_a_codex_home(tmp_path, env, message):
    folder = set_folder(tmp_path, REVIEW_FILES)
    result = run_prepare(folder, path=tmp_path, **env)
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message)


@pytest.mark.parametrize(
    ("done", "stderr"),
    [
        (1, "d002: A (A 3)\nd003: A (A 3)\nPrepared 2 rows, 1 was already done.\n"),
        (2, "d003: A (A 3)\nPrepared 1 row, 2 were already done.\n"),
    ],
)
def test_bench_prepare_prints_each_reviewed_row(tmp_path, monkeypatch, done, stderr):
    folder = set_folder(tmp_path, REVIEW_FILES)
    earlier = Recommendation(by="claude-opus-5-5", votes={"B": 3}, pick="B", reason="decided before")
    items = decided_folder_items()[:done]
    write_items(
        [item.model_copy(update={"recommendation": earlier}) for item in items], folder / "pilot.jsonl"
    )
    monkeypatch.setattr(
        "petrel_bench.cli.ask_writer",
        lambda model, prompt, schema: {
            "pick": "A",
            "reason": "fine",
            "fix": {"question": "", "why hard": ""},
        },
    )
    result = run_prepare(folder, path=tmp_path)
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", stderr)


def test_bench_prepare_releases_the_lock_when_the_terminal_closes(tmp_path, monkeypatch):
    def hang_up(model, prompt, schema):
        os.kill(os.getpid(), signal.SIGHUP)
        pytest.fail("the hang-up did not stop prepare")

    folder = set_folder(tmp_path, REVIEW_FILES)
    monkeypatch.setattr("petrel_bench.cli.ask_writer", hang_up)
    result = run_prepare(folder, path=tmp_path)
    assert result.exit_code == 128 + signal.SIGHUP
    assert sorted(path.name for path in folder.iterdir()) == [
        "drafts.jsonl",
        "question-plans.jsonl",
        "reader-checks.jsonl",
        "settings.json",
    ]


MATCH = "✓ pilot-10-dev: 3 rows, 0 decided, the JSONL and the spreadsheet match"


@pytest.mark.parametrize("in_the_set", [False, True])
def test_validate_review_folder_passes(tmp_path, monkeypatch, in_the_set):
    folder = decided_folder(tmp_path, {})
    if in_the_set:
        monkeypatch.chdir(folder)
    # A PETREL_QUESTIONS setting for the other commands does not turn the check of a set into --dir
    result = CliRunner().invoke(
        app,
        ["bench", "validate"] if in_the_set else ["bench", "validate", str(folder)],
        env={"PETREL_QUESTIONS": QUESTIONS},
    )
    assert (result.exit_code, result.stdout) == (0, f"{MATCH}\n")


def test_validate_without_a_terminal_reports_and_exits_1(tmp_path):
    folder = decided_folder(tmp_path, {})
    items = read_items(folder / "pilot-10-dev.jsonl")
    decided = items[0].model_copy(update={"decision": Decision(by="Ana", pick="B", at=T)})
    write_workbook([decided, *items[1:]], folder / "pilot-10-dev.xlsx")
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == 1
    assert result.stdout.startswith(
        "pilot-10-dev: the JSONL and the spreadsheet differ in 1 row\nd001   1 of 1\n"
    )
    assert result.stdout.endswith(
        "Suggestion: keep the Sheet version\n"
        "✗ pilot-10-dev: run petrel bench validate in a terminal to keep the JSONL or the Sheet version "
        "of each row\n"
    )
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


@pytest.mark.parametrize(
    ("leftover", "code", "lines"),
    [
        ("pilot-10-dev.recovery.jsonl", 1, ["✗ pilot-10-dev: 1 problem", UNSAVED]),
        ("pilot-10-dev.lock", 0, [MATCH]),
    ],
)
def test_validate_review_folder_reports_unsaved_picks_but_not_a_lock(tmp_path, leftover, code, lines):
    folder = decided_folder(tmp_path, {})
    (folder / leftover).write_text("")
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == code
    assert result.output.splitlines() == [line.format(folder=folder) for line in lines]


def test_validate_review_folder_names_a_missing_file(tmp_path):
    folder = decided_folder(tmp_path, {})
    (folder / "pilot-10-dev.xlsx").unlink()
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert (result.exit_code, result.output) == (
        1,
        "✗ pilot-10-dev: 1 problem\n"
        f"the spreadsheet is missing: {folder / 'pilot-10-dev.xlsx'}, "
        "run petrel bench prepare on the set again to finish it\n",
    )


def test_validate_review_folder_reports_item_problems(tmp_path):
    folder = decided_folder(tmp_path, {})
    (folder / "pilot-10-dev.jsonl").write_text((folder / "pilot-10-dev.jsonl").read_text() * 2)
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == 1
    assert "d001: another item has the same id" in result.output


def test_bench_review_saves_on_enter(tmp_path):
    folder = decided_folder(tmp_path, {})
    result = CliRunner().invoke(app, ["bench", "review", str(folder), "--by", "Sam"], input="aq\n")
    assert result.exit_code == 0
    picks = [
        (item.decision.pick, item.decision.by) if item.decision else None
        for item in read_items(folder / "pilot-10-dev.jsonl")
    ]
    assert picks == [("A", "Sam"), None, None]
    assert [path.name for path in (folder / "questions").iterdir()] == ["d001.yaml"]


def test_bench_review_drops_a_row_whose_drafts_have_no_why_hard(tmp_path):
    folder = decided_folder(tmp_path, {})
    items = read_items(folder / "pilot-10-dev.jsonl")
    no_why_hard = {
        side: [
            field.model_copy(update={"text": ""}) if field.label == "why hard" else field for field in fields
        ]
        for side, fields in items[0].sides.items()
    }
    items[0] = items[0].model_copy(update={"sides": no_why_hard})
    write_items(items, folder / "pilot-10-dev.jsonl")
    write_workbook(items, folder / "pilot-10-dev.xlsx")
    result = CliRunner().invoke(app, ["bench", "review", str(folder), "--by", "Sam"], input="dq\n")
    assert result.exit_code == 0, result.output
    picks = [
        item.decision.pick if item.decision else None for item in read_items(folder / "pilot-10-dev.jsonl")
    ]
    assert picks == ["drop", None, None]
    assert list((folder / "questions").iterdir()) == []


def make_sets(tmp_path):
    parent = tmp_path / "reviews"
    parent.mkdir()
    first = decided_folder(parent, {})
    first.rename(parent / "a-set")
    (parent / "a-set" / "pilot-10-dev.jsonl").rename(parent / "a-set" / "a-set.jsonl")
    (parent / "a-set" / "pilot-10-dev.xlsx").rename(parent / "a-set" / "a-set.xlsx")
    second = decided_folder(parent, DECIDED)
    second.rename(parent / "b-set")
    (parent / "b-set" / "pilot-10-dev.jsonl").rename(parent / "b-set" / "b-set.jsonl")
    (parent / "b-set" / "pilot-10-dev.xlsx").rename(parent / "b-set" / "b-set.xlsx")
    (parent / "notes").mkdir()
    (parent / "readme.txt").write_text("x")
    return parent


def test_review_lists_the_sets_and_asks_the_name(tmp_path):
    parent = make_sets(tmp_path)
    result = CliRunner().invoke(app, ["bench", "review", str(parent)], input="7\n1\n  \nSam\nq\n")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith(
        "1  a-set  0 of 3 decided\n2  b-set  3 of 3 decided\n"
        "Set number: 7\nSet number: 1\nYour name:   \nYour name: Sam\n"
    )
    assert (parent / "a-set" / "questions").is_dir()


def test_review_without_a_set_says_how_to_make_one(tmp_path):
    (tmp_path / "notes").mkdir()
    result = CliRunner().invoke(app, ["bench", "review", str(tmp_path)])
    assert (result.exit_code, result.stdout) == (1, "")
    assert result.stderr == "no question set here, make one with petrel bench prepare\n"


RENAMED = (
    "c-set.jsonl is missing, and the folder holds b-set.jsonl, b-set.xlsx. "
    "Rename the folder back, or rename these files to match the folder name"
)


def test_review_lists_a_renamed_set_with_its_fix(tmp_path):
    parent = make_sets(tmp_path)
    (parent / "b-set").rename(parent / "c-set")
    result = CliRunner().invoke(app, ["bench", "review", str(parent), "--by", "Sam"], input="2\n")
    assert result.exit_code == 1
    assert result.stdout == f"1  a-set  0 of 3 decided\n2  c-set  {RENAMED}\nSet number: 2\n"
    assert result.stderr == f"c-set does not pass bench validate:\n{RENAMED}\n"


def test_validate_of_a_renamed_set_names_the_expected_file(tmp_path):
    parent = make_sets(tmp_path)
    renamed = (parent / "b-set").rename(parent / "c-set")
    before = {path.name: path.read_bytes() for path in renamed.iterdir() if path.is_file()}
    result = CliRunner().invoke(app, ["bench", "validate", str(renamed)])
    assert (result.exit_code, result.stdout) == (1, f"✗ c-set: 1 problem\n{RENAMED}\n")
    assert {path.name: path.read_bytes() for path in renamed.iterdir() if path.is_file()} == before


def test_bench_review_stops_at_a_lock(tmp_path):
    folder = decided_folder(tmp_path, {})
    lock = folder / "pilot-10-dev.lock"
    lock.touch()
    result = CliRunner().invoke(app, ["bench", "review", str(folder), "--by", "Sam"])
    assert (result.exit_code, result.stdout) == (1, "")
    assert result.stderr == f"another petrel command is using {folder}. If none is running, remove {lock}\n"


def test_validate_question_files_without_types_option(monkeypatch):
    monkeypatch.delenv("PETREL_QUESTION_TYPES", raising=False)
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", QUESTIONS])
    assert result.exit_code == 0, result.output


def test_env_file_value_reaches_an_option_default(tmp_path):
    env_file = tmp_path / "settings.env"
    env_file.write_text(f"PETREL_QUESTIONS={QUESTIONS}\n")
    environment = {key: value for key, value in os.environ.items() if key != "PETREL_QUESTIONS"}
    environment["PETREL_ENV_FILE"] = str(env_file)
    result = subprocess.run(
        [sys.executable, "-c", "from petrel_bench.cli import app; app()", "bench", "validate"],
        env=environment,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
