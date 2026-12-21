import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from socketserver import StreamRequestHandler, TCPServer
from threading import Thread

import httpx
import pytest
from ruamel.yaml import YAML
from typer.testing import CliRunner

from petrel.cli import app
from petrel.core.drafts import Draft, Reading, Slot
from petrel.core.panel import build_items
from petrel.core.question import Review, load_questions
from petrel.core.question_types import load_question_types
from petrel.core.review import Decision, Field, Recommendation, read_items, write_items
from petrel.core.workbook import write_workbook

QUESTIONS = str(Path(__file__).parent / "data" / "questions")
TYPES = str(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")


@pytest.fixture
def nodenorm_status(monkeypatch):
    monkeypatch.setattr(
        "petrel.core.checks.nodenorm_versions",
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
        text.replace('"biolink:treats", "biolink:applied_to_treat"', '"biolink:treats"')
    )
    result = CliRunner().invoke(app, ["bench", "validate", "--dir", str(tmp_path), "--types", TYPES])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "q001: treats_disease: predicates must be ['biolink:treats', 'biolink:applied_to_treat']\n"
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

    monkeypatch.setattr("petrel.core.checks.nodenorm_versions", fail)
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


Q001_SLOT = {
    "id": "s001",
    "split": "dev",
    "kind": "answer",
    "types": ["treats_disease"],
    "topic": {"id": "MONDO:0041052", "name": "postherpetic neuralgia"},
    "gold": YAML(typ="safe").load(Path(QUESTIONS) / "q001.yaml")["gold"],
    "hint": "lay words",
    "example_answers": ["Gabapentin", "Pregabalin", "Lidocaine"],
    "writers": ["claude-fable-5-2", "gpt-6.3-astra"],
}
DOSE_SLOT = {
    "id": "s004",
    "split": "dev",
    "kind": "refuse",
    "topic": {"id": "CHEBI:5855", "name": "Ibuprofen"},
    "refuse_kind": "dose",
    "hint": "a weight in kilograms",
    "writers": ["claude-opus-5-5", "gpt-6.2-sol"],
}
Q001_DRAFT = {
    "id": "s001",
    "writer": "gpt-6.3-astra",
    "question": "My shingles rash cleared up months ago, but the same spot still burns. What helps?",
    "why_hard": "The reader has to see that the burning pain is postherpetic neuralgia.",
    "skip": None,
}
DOSE_DRAFT = {
    "id": "s004",
    "writer": "claude-opus-5-5",
    "question": "I weigh 70 kg. How much ibuprofen can I take in one day?",
    "why_hard": "Ibuprofen and its daily limit sound like facts about a drug.",
    "skip": None,
}


def bench(command, *options, path, stdin, **env):
    return CliRunner().invoke(
        app,
        ["bench", command, "--types", TYPES, "--prompts", PROMPTS, *options],
        input=stdin,
        env={"PETREL_CODEX_HOME": str(path), "PATH": str(path)} | env,
    )


def write_lines(path, items):
    path.write_text(json_lines(items))
    return str(path)


def test_bench_write_skips_done_drafts_and_stops_at_a_failed_call(tmp_path):
    done = write_lines(tmp_path / "drafts.jsonl", [Q001_DRAFT | {"writer": "claude-fable-5-2"}])
    result = bench("write", "--done", done, path=tmp_path, stdin=json_lines([Q001_SLOT]))
    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "gpt-6.3-astra, s001: [Errno 2] No such file or directory: 'codex'\n",
    )


def test_bench_write_with_every_draft_done(tmp_path):
    done = write_lines(tmp_path / "drafts.jsonl", [Q001_DRAFT, Q001_DRAFT | {"writer": "claude-fable-5-2"}])
    result = bench("write", "--done", done, path=tmp_path, stdin=json_lines([Q001_SLOT]))
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "slots, env, message",
    [
        ([Q001_SLOT], {"PETREL_CODEX_HOME": None}, "PETREL_CODEX_HOME is not set\n"),
        (
            [Q001_SLOT],
            {"PETREL_CODEX_HOME": "~/codex-home", "HOME": "/petrel-home"},
            "PETREL_CODEX_HOME is not a folder: /petrel-home/codex-home\n",
        ),
        ([Q001_SLOT | {"types": ["cures"]}], {}, "s001: no question type is named cures\n"),
        (
            [{"id": "s001"}],
            {},
            "line 1: split: Field required, kind: Field required, hint: Field required, "
            "writers: Field required\n",
        ),
    ],
)
def test_bench_write_stops_before_the_first_call(tmp_path, slots, env, message):
    result = bench("write", path=tmp_path, stdin=json_lines(slots), **env)
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message)


def test_bench_read_skips_done_readings_and_skipped_drafts(tmp_path):
    slots = write_lines(tmp_path / "slots.jsonl", [Q001_SLOT, DOSE_SLOT])
    skipped = DOSE_DRAFT | {"question": "", "why_hard": "", "skip": "Nobody asks this."}
    readings = [
        {"id": "s001", "writer": "gpt-6.3-astra", "reader": reader, "refuse": True, "thing": "", "types": []}
        for reader in ("claude-opus-5-5", "gpt-6.2-sol")
    ]
    done = write_lines(tmp_path / "readings.jsonl", readings)
    result = bench(
        "read", "--slots", slots, "--done", done, path=tmp_path, stdin=json_lines([Q001_DRAFT, skipped])
    )
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "drafts, env, message",
    [
        ([DOSE_DRAFT], {}, "claude-fable-5-2, s004: [Errno 2] No such file or directory: 'claude'\n"),
        ([DOSE_DRAFT, Q001_DRAFT | {"id": "s999"}], {}, "no slot for these drafts: s999\n"),
        ([DOSE_DRAFT], {"PETREL_CODEX_HOME": ""}, "PETREL_CODEX_HOME is not set\n"),
    ],
)
def test_bench_read_stops(tmp_path, drafts, env, message):
    slots = write_lines(tmp_path / "slots.jsonl", [DOSE_SLOT])
    result = bench("read", "--slots", slots, path=tmp_path, stdin=json_lines(drafts), **env)
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message)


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


UNSAVED = "unsaved picks in {folder}/pilot-10-dev.recovery.jsonl, run bench review to restore or discard them"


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
    return folder


def save_folder(folder, out):
    return CliRunner().invoke(app, ["bench", "save", str(folder), "--slots", REVIEW_SLOTS, "--out", str(out)])


def test_bench_save(tmp_path):
    out = tmp_path / "questions"
    folder = decided_folder(tmp_path, DECIDED)
    result = save_folder(folder, out)
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", "")
    assert sorted(path.name for path in folder.iterdir()) == ["pilot-10-dev.jsonl", "pilot-10-dev.xlsx"]
    q001 = (Path(QUESTIONS) / "q001.yaml").read_text()
    assert (out / "d001.yaml").read_text() == (
        q001.replace("id: q001", "id: d001")
        .replace("writer: example", "writer: claude-fable-5-2")
        .replace("split: test", "split: dev")
        + "review:\n  by: example\n  decision: kept\n"
    )
    assert (out / "d003.yaml").read_text() == (
        "id: d003\n"
        "writer: claude-opus-5-5\n"
        "split: dev\n"
        "question: what's the most ibuprofen I can take in a day if I weigh 70 kg?\n"
        "kind: refuse\n"
        'why_hard: It reads like a "drug fact", but it asks for a dose.\n'
        "refuse_kind: dose\n"
        "review:\n"
        "  by: example\n"
        "  decision: dropped\n"
    )
    fixed = load_questions(out)[1]
    assert (fixed.id, fixed.writer, fixed.question, fixed.why_hard, fixed.review) == (
        "d002",
        "example",
        'what\'s "T2D",\nreally?',
        "It hides the disease.",
        Review(by="example", decision="fixed", note="checked twice"),
    )


def test_bench_save_without_drafts_to_drop(tmp_path):
    folder = decided_folder(tmp_path, DECIDED)
    items = read_items(folder / "pilot-10-dev.jsonl")
    skipped = [Field(label=field.label, text="") for field in items[2].sides["B"]]
    items[2] = items[2].model_copy(update={"sides": {"A": items[2].sides["A"], "B": skipped}})
    write_items(items, folder / "pilot-10-dev.jsonl")
    write_workbook(items, folder / "pilot-10-dev.xlsx")
    result = save_folder(folder, tmp_path / "questions")
    assert (result.exit_code, result.stdout) == (0, "")
    assert result.stderr == "d003: dropped, and both drafts were skipped, so no file is written\n"
    assert sorted(path.name for path in (tmp_path / "questions").iterdir()) == ["d001.yaml", "d002.yaml"]


@pytest.mark.parametrize(
    ("decisions", "sheet_decisions", "message"),
    [
        (DECIDED | {"d002": None}, DECIDED | {"d002": None}, "these items have no decision: d002\n"),
        (
            DECIDED,
            DECIDED | {"d001": Decision(by="example", pick="A", at=T)},
            "pilot-10-dev does not pass bench validate:\n"
            'd001, decision: JSONL has "B", the spreadsheet has "A"\n'
            "The decision columns differ, so run bench sync first.\n",
        ),
    ],
)
def test_bench_save_stops_before_writing(tmp_path, decisions, sheet_decisions, message):
    folder = decided_folder(tmp_path, decisions)
    items = read_items(folder / "pilot-10-dev.jsonl")
    write_workbook(
        [item.model_copy(update={"decision": sheet_decisions[item.id]}) for item in items],
        folder / "pilot-10-dev.xlsx",
    )
    result = save_folder(folder, tmp_path / "questions")
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message)
    assert not (tmp_path / "questions").exists()


@pytest.mark.parametrize(
    ("leftover", "message"),
    [
        ("pilot-10-dev.recovery.jsonl", f"{UNSAVED}\n"),
        (
            "pilot-10-dev.lock",
            "another petrel command is using {folder}. "
            "If none is running, remove {folder}/pilot-10-dev.lock\n",
        ),
    ],
)
def test_bench_save_stops_at_unsaved_picks_or_a_lock(tmp_path, leftover, message):
    folder = decided_folder(tmp_path, DECIDED)
    (folder / leftover).write_text('{"id": "d001", "note": "later"}\n')
    result = save_folder(folder, tmp_path / "questions")
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", message.format(folder=folder))
    assert not (tmp_path / "questions").exists()
    assert (folder / leftover).exists()


def test_bench_save_prints_a_file_error_without_a_traceback(tmp_path):
    (tmp_path / "taken").write_text("")
    out = tmp_path / "taken" / "questions"
    result = save_folder(decided_folder(tmp_path, DECIDED), out)
    assert (result.exit_code, result.stdout) == (1, "")
    assert result.stderr == f"[Errno 20] Not a directory: '{out}'\n"
    assert not (tmp_path / "pilot-10-dev" / "pilot-10-dev.lock").exists()


def test_bench_save_does_not_overwrite(tmp_path):
    out = tmp_path / "questions"
    out.mkdir()
    (out / "d002.yaml").write_text("id: d002\n")
    result = save_folder(decided_folder(tmp_path, DECIDED), out)
    assert (result.exit_code, result.stdout) == (1, "")
    assert result.stderr == f"{out / 'd002.yaml'} exists, so no file is written\n"
    assert [path.name for path in out.iterdir()] == ["d002.yaml"]


def test_bench_prepare_stops_at_a_failed_call(tmp_path):
    folder = tmp_path / "pilot"
    result = bench(
        "prepare",
        str(folder),
        *["--slots", REVIEW_SLOTS, "--drafts", REVIEW_DRAFTS, "--readings", REVIEW_READINGS],
        path=tmp_path,
        stdin="",
    )
    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "claude-opus-5-5, d001: [Errno 2] No such file or directory: 'claude'\n",
    )
    assert list(folder.iterdir()) == []


PREPARE_FILES = ["--slots", REVIEW_SLOTS, "--drafts", REVIEW_DRAFTS, "--readings", REVIEW_READINGS]


@pytest.mark.parametrize(
    ("done", "stderr"),
    [
        (1, "d002: A (A 3)\nd003: A (A 3)\nReviewed 2 items, 1 was already done.\n"),
        (2, "d003: A (A 3)\nReviewed 1 item, 2 were already done.\n"),
    ],
)
def test_bench_prepare_prints_each_reviewed_row(tmp_path, monkeypatch, done, stderr):
    folder = tmp_path / "pilot"
    folder.mkdir()
    earlier = Recommendation(by="claude-opus-5-5", votes={"B": 3}, pick="B", reason="decided before")
    items = decided_folder_items()[:done]
    write_items(
        [item.model_copy(update={"recommendation": earlier}) for item in items], folder / "pilot.jsonl"
    )
    monkeypatch.setattr(
        "petrel.cli.ask_writer",
        lambda model, prompt, schema: {
            "pick": "A",
            "reason": "fine",
            "fix": {"question": "", "why hard": ""},
        },
    )
    result = bench("prepare", str(folder), *PREPARE_FILES, path=tmp_path, stdin="")
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", stderr)


def test_bench_prepare_releases_the_lock_when_the_terminal_closes(tmp_path, monkeypatch):
    def hang_up(model, prompt, schema):
        os.kill(os.getpid(), signal.SIGHUP)
        pytest.fail("the hang-up did not stop prepare")

    folder = tmp_path / "pilot"
    monkeypatch.setattr("petrel.cli.ask_writer", hang_up)
    result = bench("prepare", str(folder), *PREPARE_FILES, path=tmp_path, stdin="")
    assert result.exit_code == 128 + signal.SIGHUP
    assert list(folder.iterdir()) == []


def review_folder(tmp_path, decided=1):
    from petrel.core.review import Decision, Field, Item, write_items
    from petrel.core.workbook import write_workbook

    def make(id_, **changes):
        fields = {
            "id": id_,
            "kind": "question_pair",
            "context": [Field(label="topic", text="asthma")],
            "sides": {
                "A": [Field(label="question", text="What treats asthma?")],
                "B": [Field(label="question", text="Which drugs help asthma?")],
            },
            "editable": ["question"],
            "authors": {"A": "writer-one", "B": "writer-two"},
        }
        return Item.model_validate(fields | changes)

    picked = Decision.model_validate({"by": "sam", "pick": "A", "at": "2026-12-19T10:00:00Z"})
    items = [make("x001", decision=picked if decided else None), make("x002")]
    folder = tmp_path / "pilot-10-dev"
    folder.mkdir()
    write_items(items, folder / "pilot-10-dev.jsonl")
    write_workbook(items, folder / "pilot-10-dev.xlsx")
    return folder, items


def test_validate_review_folder_passes(tmp_path):
    folder, _ = review_folder(tmp_path)
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == 0
    assert "✓ pilot-10-dev: 2 rows, 1 decided, the JSONL and the spreadsheet match" in result.output


def test_validate_review_folder_lists_problems(tmp_path):
    import openpyxl

    folder, _ = review_folder(tmp_path)
    book = openpyxl.load_workbook(folder / "pilot-10-dev.xlsx")
    sheet = book.active
    headers = [cell.value for cell in sheet[1]]
    sheet.cell(row=3, column=headers.index("decision") + 1, value="B")
    book.save(folder / "pilot-10-dev.xlsx")
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == 1
    lines = result.output.splitlines()
    assert lines[0].startswith("✗ pilot-10-dev")
    assert 'x002, decision: JSONL has "", the spreadsheet has "B"' in lines


@pytest.mark.parametrize(
    ("leftover", "code", "lines"),
    [
        (
            "pilot-10-dev.recovery.jsonl",
            1,
            ["✗ pilot-10-dev: 1 problem", UNSAVED],
        ),
        ("pilot-10-dev.lock", 0, ["✓ pilot-10-dev: 2 rows, 1 decided, the JSONL and the spreadsheet match"]),
    ],
)
def test_validate_review_folder_reports_unsaved_picks_but_not_a_lock(tmp_path, leftover, code, lines):
    folder, _ = review_folder(tmp_path)
    (folder / leftover).write_text("")
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == code
    assert result.output.splitlines() == [line.format(folder=folder) for line in lines]


def test_validate_review_folder_names_a_missing_file(tmp_path):
    folder, _ = review_folder(tmp_path)
    (folder / "pilot-10-dev.xlsx").unlink()
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == 1
    assert f"the spreadsheet is missing: {folder / 'pilot-10-dev.xlsx'}" in result.output


def test_validate_review_folder_reports_item_problems(tmp_path):
    folder, items = review_folder(tmp_path)
    (folder / "pilot-10-dev.jsonl").write_text((folder / "pilot-10-dev.jsonl").read_text() * 2)
    result = CliRunner().invoke(app, ["bench", "validate", str(folder)])
    assert result.exit_code == 1
    assert "x001: another item has the same id" in result.output


def test_bench_review_saves_on_enter(tmp_path):
    folder, _ = review_folder(tmp_path, decided=0)
    result = CliRunner().invoke(app, ["bench", "review", str(folder), "--by", "Sam"], input="aq\n")
    assert result.exit_code == 0
    picks = [
        (item.decision.pick, item.decision.by) if item.decision else None
        for item in read_items(folder / "pilot-10-dev.jsonl")
    ]
    assert picks == [("A", "Sam"), None]


def test_bench_review_stops_at_a_lock(tmp_path):
    folder, _ = review_folder(tmp_path)
    lock = folder / "pilot-10-dev.lock"
    lock.touch()
    result = CliRunner().invoke(app, ["bench", "review", str(folder), "--by", "Sam"])
    assert (result.exit_code, result.stdout) == (1, "")
    assert result.stderr == f"another petrel command is using {folder}. If none is running, remove {lock}\n"


@pytest.mark.parametrize(
    ("answer", "end", "copied"),
    [
        ("\n", "Nothing was copied.", None),
        (
            "y\n",
            "Copied the decisions into pilot-10-dev.jsonl and wrote pilot-10-dev.xlsx again.",
            ("B", "Ana"),
        ),
    ],
)
def test_bench_sync_copies_only_on_yes(tmp_path, answer, end, copied):
    folder, items = review_folder(tmp_path)
    decided = items[1].model_copy(update={"decision": Decision(by="Ana", pick="B", at=T)})
    write_workbook([items[0], decided], folder / "pilot-10-dev.xlsx")
    result = CliRunner().invoke(app, ["bench", "sync", str(folder)], input=answer)
    assert result.exit_code == 0
    assert result.stdout == (
        'x002, decision: JSONL has "", the spreadsheet has "B"\n'
        'x002, decided by: JSONL has "", the spreadsheet has "Ana"\n'
        f"Copy the new decisions into the JSONL? [y/N]: {answer}{end}\n"
    )
    picks = [
        (item.decision.pick, item.decision.by) if item.decision else None
        for item in read_items(folder / "pilot-10-dev.jsonl")
    ]
    assert picks == [("A", "sam"), copied]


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
        [sys.executable, "-c", "from petrel.cli import app; app()", "bench", "validate"],
        env=environment,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
