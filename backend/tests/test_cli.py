import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from petrel.cli import app

QUESTIONS = str(Path(__file__).parent / "data" / "questions")
TYPES = str(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")

CHECKED = {
    "schema_version": "2.0.0",
    "biolink_version": "4.4.4",
    "checked_on": "2026-12-19",
    "description": "Execution completed, obtained 16 results in 48ms.",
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


def test_annotate_answers_without_a_query():
    answers = json_lines([Q004_REFUSED_ANSWER, {"id": "q001", "refused": False, "raw": "I am not sure."}])
    result = CliRunner().invoke(
        app, ["annotate", "--dir", QUESTIONS], input=answers, env={"HTTPS_PROXY": "http://127.0.0.1:9"}
    )
    assert result.exit_code == 0
    assert result.stdout == (
        '{"id":"q004","refused":true,"query":null,"raw":"","trapi_errors":[],"normalized":{},'
        '"retrieved":null}\n'
        '{"id":"q001","refused":false,"query":null,"raw":"I am not sure.",'
        '"trapi_errors":["error.petrel.no_query"],"normalized":{},"retrieved":null}\n'
    )


@pytest.mark.parametrize("value", ["NaN", "-Infinity", '"\\ud800"'])
def test_annotate_query_that_cannot_be_sent(value):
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
        '"trapi_errors":["error.petrel.not_json"],"normalized":{},"retrieved":null}\n'
        '{"id":"q004","refused":true,"query":null,"raw":"","trapi_errors":[],"normalized":{},'
        '"retrieved":null}\n'
    )
    scored = CliRunner().invoke(app, ["score", "--dir", QUESTIONS], input=result.stdout)
    assert json.loads(scored.stdout.splitlines()[0])["errors"] == ["invalid_trapi"]


def test_blank_lines_are_skipped():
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
