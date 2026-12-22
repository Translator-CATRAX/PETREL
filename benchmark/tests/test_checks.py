import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from petrel_bench.questions.checks import (
    Lookup,
    RetrieverResult,
    annotate_answers,
    categories_by_id,
    check_golds_in_use,
    check_ids,
    check_pinned_categories,
    check_retriever_result,
    compare_lookups,
    normalized_ids,
    parse_retriever_result,
    read_answer_ids,
    read_failed_lookup,
    read_lookup,
)
from petrel_bench.questions.question import GoldNode, load_questions
from petrel_bench.runs.score import Answer, Retrieved
from petrel_core.nodenorm import nodenorm_versions, preferred_ids

DATA = Path(__file__).parent / "data"
QUESTION_BY_ID = {question.id: question for question in load_questions(DATA / "questions")}


def load(name):
    return json.loads((DATA / name).read_text())


def gold_of(question_id):
    return QUESTION_BY_ID[question_id].gold


def test_preferred_ids():
    assert preferred_ids(load("nodenorm_response.json")) == {
        "MONDO:0041052": "MONDO:0041052",
        "UMLS:C0032768": "MONDO:0041052",
        "MONDO:9999999": None,
    }


def test_normalized_ids():
    normalized = normalized_ids(load("nodenorm_response.json"))
    assert normalized["MONDO:9999999"] is None
    assert normalized["UMLS:C0032768"].model_dump() == {
        "id": "MONDO:0041052",
        "categories": [
            "biolink:Disease",
            "biolink:DiseaseOrPhenotypicFeature",
            "biolink:OntologyClass",
            "biolink:BiologicalEntity",
            "biolink:ThingWithTaxon",
            "biolink:NamedThing",
        ],
    }


def test_parse_retriever_result():
    assert parse_retriever_result(load("retriever_response.json")) == RetrieverResult(
        status="Success", results=16, schema_version="2.0.0", biolink_version="4.4.4", logged_errors=[]
    )


def test_parse_retriever_result_without_versions_and_results():
    assert parse_retriever_result({"status": "Failed", "message": None, "logs": None}) == RetrieverResult(
        status="Failed", results=0, schema_version=None, biolink_version=None, logged_errors=[]
    )


def test_query_that_is_too_large():
    assert check_retriever_result(parse_retriever_result(load("retriever_too_large_response.json"))) == [
        "Retriever returned Success with 0 results: Query too large: it would build 343,714 intermediate "
        "paths, over this server's limit of 200,000. Narrow it with more specific ids, categories or "
        "predicates."
    ]


def test_read_answer_ids():
    ids = read_answer_ids(load("retriever_response.json"), "answer")
    assert len(ids) == 16
    assert "CHEBI:127780" in ids


@pytest.mark.parametrize(
    "status, expected",
    [
        ("Success", False),
        ("Failed", True),
        ("UnsupportedConstraint", True),
        ("QueryNotTraversable", True),
    ],
)
def test_read_lookup_doubts_every_status_but_success(status, expected):
    lookup = read_lookup(load("retriever_response.json") | {"status": status}, "answer")
    assert (lookup.status, len(lookup.ids), lookup.is_doubtful) == (status, 16, expected)


REQUEST = httpx.Request("POST", "https://retriever.example/query")


def status_error(code, **body):
    response = httpx.Response(code, request=REQUEST, **body)
    return httpx.HTTPStatusError(str(code), request=REQUEST, response=response)


@pytest.mark.parametrize(
    "error, status, expected",
    [
        (status_error(400), "HTTP 400", False),
        (status_error(413), "HTTP 413", False),
        (status_error(422), "HTTP 422", False),
        (status_error(404), "HTTP 404", True),
        (status_error(424), "HTTP 424", True),
        (status_error(429), "HTTP 429", True),
        (status_error(502), "HTTP 502", True),
        (httpx.ConnectError("refused"), "ConnectError", True),
        (httpx.DecodingError("broken"), "DecodingError", True),
    ],
)
def test_read_failed_lookup_doubts_retriever_trouble(error, status, expected):
    lookup = read_failed_lookup(error)
    assert (lookup.status, lookup.ids, lookup.is_doubtful) == (status, frozenset(), expected)


def test_read_lookup_keeps_what_retriever_says():
    lookup = read_lookup(load("retriever_response.json"), "answer")
    assert (lookup.schema_version, lookup.biolink_version) == ("2.0.0", "4.4.4")
    assert lookup.description == "Execution completed, obtained 16 results in 48ms."
    assert lookup.logged_errors == []


def test_read_lookup_keeps_logged_errors():
    lookup = read_lookup(load("retriever_too_large_response.json"), "answer")
    assert (lookup.status, lookup.ids) == ("Success", frozenset())
    assert lookup.logged_errors == [
        "Query too large: it would build 343,714 intermediate paths, over this server's limit of 200,000. "
        "Narrow it with more specific ids, categories or predicates."
    ]


@pytest.mark.parametrize(
    "error, versions, description, logged_errors",
    [
        pytest.param(
            status_error(
                422,
                json={
                    "status": "QueryNotTraversable",
                    "schema_version": "2.0.0",
                    "biolink_version": "4.4.4",
                    "description": "Query terminated due to validation errors. See logs for more details.",
                    "logs": [
                        {"level": "INFO", "message": "Begin processing tier-0 job."},
                        {
                            "level": "ERROR",
                            "message": "Validation Error: Retriever does not handle inferred-type queries.",
                        },
                    ],
                },
            ),
            ("2.0.0", "4.4.4"),
            "Query terminated due to validation errors. See logs for more details.",
            ["Validation Error: Retriever does not handle inferred-type queries."],
            id="retriever_error",
        ),
        pytest.param(status_error(502, content=b"<html>"), (None, None), None, [], id="html_error"),
        pytest.param(
            status_error(404, json={"schema_version": 2, "biolink_version": None, "description": {"a": 1}}),
            (None, None),
            None,
            [],
            id="not_text",
        ),
        pytest.param(httpx.ConnectError("refused"), (None, None), None, [], id="no_reply"),
    ],
)
def test_read_failed_lookup_keeps_the_reason(error, versions, description, logged_errors):
    lookup = read_failed_lookup(error)
    assert (lookup.schema_version, lookup.biolink_version) == versions
    assert lookup.description == description
    assert lookup.logged_errors == logged_errors


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"level": "ERROR"}, id="no_message"),
        pytest.param({"level": "ERROR", "message": None}, id="null_message"),
        pytest.param("ERROR: Tier 0 is down.", id="not_a_dict"),
    ],
)
def test_read_failed_lookup_keeps_only_logged_text(entry):
    error = status_error(500, json={"logs": [entry, {"level": "ERROR", "message": "Tier 0 is down."}]})
    assert read_failed_lookup(error).logged_errors == ["Tier 0 is down."]


def test_compare_lookups():
    lookup = Lookup(
        status="Success",
        ids=frozenset({"CHEBI:1", "CHEBI:2", "CHEBI:3"}),
        is_doubtful=False,
        schema_version="2.0.0",
        biolink_version=None,
        description="Execution completed, obtained 3 results in 48ms.",
        logged_errors=["Tier 0 is slow."],
        checked_on="2026-12-19",
    )
    gold_lookup = replace(
        lookup, ids=frozenset({"CHEBI:2", "CHEBI:4"}), logged_errors=[], checked_on="2026-12-18"
    )
    assert compare_lookups(lookup, gold_lookup) == Retrieved(
        status="Success",
        answers=3,
        gold_answers=2,
        shared=1,
        schema_version="2.0.0",
        biolink_version=None,
        checked_on="2026-12-19",
        description="Execution completed, obtained 3 results in 48ms.",
        logged_errors=["Tier 0 is slow."],
    )


def with_nodes(gold, **nodes):
    return gold.model_copy(update={"nodes": {**gold.nodes, **nodes}})


def test_check_ids():
    gold = gold_of("q001")
    recorded = preferred_ids(load("nodenorm_response.json"))
    assert check_ids(gold, {"MONDO:0041052": "MONDO:0041052"}) == []
    umls = with_nodes(gold, start=GoldNode(ids=["UMLS:C0032768"], categories=["biolink:Disease"]))
    assert check_ids(umls, recorded) == ["UMLS:C0032768 normalizes to MONDO:0041052, use the preferred ID"]
    unknown = with_nodes(gold, start=GoldNode(ids=["MONDO:9999999"], categories=["biolink:Disease"]))
    assert check_ids(unknown, recorded) == ["MONDO:9999999 is unknown to Node Normalization"]


def test_check_ids_checks_every_pinned_id():
    gold = with_nodes(
        gold_of("q001"),
        start=GoldNode(ids=["MONDO:0041052", "MONDO:9999999"], categories=["biolink:Disease"]),
    )
    assert check_ids(gold, preferred_ids(load("nodenorm_response.json"))) == [
        "MONDO:9999999 is unknown to Node Normalization"
    ]


def test_check_golds_in_use():
    q001 = gold_of("q001")
    changed = with_nodes(q001, start=GoldNode(ids=["UMLS:C0032768"], categories=["biolink:Disease"]))
    unknown = with_nodes(q001, start=GoldNode(ids=["MONDO:9999999"], categories=["biolink:Disease"]))
    preferred = preferred_ids(load("nodenorm_response.json"))
    check_golds_in_use({"q001": q001}, preferred)
    with pytest.raises(ValueError) as error:
        check_golds_in_use({"q001": q001, "q005": changed, "q006": unknown}, preferred)
    assert str(error.value) == (
        "q005: UMLS:C0032768 normalizes to MONDO:0041052, use the preferred ID\n"
        "q006: MONDO:9999999 is unknown to Node Normalization"
    )


@pytest.mark.parametrize(
    "ids, categories, expected",
    [
        (["MONDO:0041052"], ["biolink:Disease"], []),
        (
            ["MONDO:0041052"],
            ["biolink:PhenotypicFeature"],
            ["MONDO:0041052 is not a biolink:PhenotypicFeature in Node Normalization"],
        ),
        (
            ["MONDO:0041052"],
            ["biolink:Disease", "biolink:PhenotypicFeature"],
            ["MONDO:0041052 is not a biolink:PhenotypicFeature in Node Normalization"],
        ),
        (["MONDO:9999999"], ["biolink:PhenotypicFeature"], []),
        (
            ["MONDO:9999999", "MONDO:0041052"],
            ["biolink:PhenotypicFeature"],
            ["MONDO:0041052 is not a biolink:PhenotypicFeature in Node Normalization"],
        ),
    ],
)
def test_check_pinned_categories(ids, categories, expected):
    gold = with_nodes(gold_of("q001"), start=GoldNode(ids=ids, categories=categories))
    assert check_pinned_categories(gold, categories_by_id(load("nodenorm_response.json"))) == expected


@pytest.mark.parametrize(
    "status, results, logged_errors, expected",
    [
        ("Success", 1, [], []),
        ("Success", 0, [], ["Retriever returned Success with 0 results"]),
        ("UnsupportedConstraint", 0, [], ["Retriever returned UnsupportedConstraint with 0 results"]),
        ("Failed", 3, [], ["Retriever returned Failed with 3 results"]),
        ("Failed", 0, ["No.", "Stop."], ["Retriever returned Failed with 0 results: No. Stop."]),
    ],
)
def test_check_retriever_result(status, results, logged_errors, expected):
    result = RetrieverResult(
        status=status,
        results=results,
        schema_version="2.0.0",
        biolink_version="4.4.4",
        logged_errors=logged_errors,
    )
    assert check_retriever_result(result) == expected


STATUS = {"version": "2.5.1", "babel_version": "2026jul22", "biolink_model": {"tag": "v4.4.3", "url": "x"}}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"version": "2.5.1", "biolink_model": {"tag": "v4.4.3"}}, "'babel_version'"),
        ({"version": "2.5.1", "babel_version": "x", "biolink_model": None}, "TypeError"),
        ([], "TypeError"),
    ],
)
def test_nodenorm_versions_with_a_bad_status(body, message):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    with pytest.raises(ValueError, match="Node Normalization status has no usable version fields") as raised:
        nodenorm_versions(client)
    assert message in str(raised.value)


def test_nodenorm_versions_with_a_failed_status_call():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    with pytest.raises(httpx.HTTPError, match="^Node Normalization status: Server error '503"):
        nodenorm_versions(client)


def test_annotate_saves_the_service_versions():
    def respond(request):
        assert str(request.url) == "https://nodenormalization-sri.renci.org/status"
        return httpx.Response(200, json=STATUS)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(respond))
    answers = [Answer(id="q004", refused=True), Answer(id="q004", refused=True)]
    annotated = list(annotate_answers(load_questions(DATA / "questions"), answers, client))
    assert [answer.services for answer in annotated] == [
        {"nodenorm": "2.5.1", "babel": "2026jul22", "biolink": "v4.4.3", "retriever": "http://127.0.0.1:8000"}
    ] * 2
