import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from petrel.core.checks import (
    Lookup,
    RetrieverResult,
    categories_by_id,
    check_golds_in_use,
    check_ids,
    check_meta_kg,
    check_pinned_categories,
    check_retriever_result,
    check_turned_result,
    compare_lookups,
    normalized_ids,
    parse_meta_kg,
    parse_retriever_result,
    preferred_ids,
    read_answer_ids,
    read_failed_lookup,
    read_lookup,
)
from petrel.core.question import GoldNode, load_questions
from petrel.core.score import Retrieved

DATA = Path(__file__).parent / "data"
QUESTION_BY_ID = {question.id: question for question in load_questions(DATA / "questions")}


def load(name):
    return json.loads((DATA / name).read_text())


def gold_of(question_id):
    return QUESTION_BY_ID[question_id].gold


def meta_kg():
    return parse_meta_kg(load("meta_kg_sample.json"))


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


def test_parse_meta_kg():
    meta_kg = parse_meta_kg(load("meta_kg_sample.json"))
    assert len(meta_kg.categories) == 5 and len(meta_kg.triples) == 45
    assert ("biolink:SmallMolecule", "biolink:treats", "biolink:Disease") in meta_kg.triples


def test_parse_retriever_result():
    assert parse_retriever_result(load("retriever_response.json")) == RetrieverResult(
        status="Success", results=16, schema_version="2.0.0", biolink_version="4.4.4"
    )


def test_parse_retriever_result_without_versions_and_results():
    assert parse_retriever_result({"status": "Failed", "message": None}) == RetrieverResult(
        status="Failed", results=0, schema_version=None, biolink_version=None
    )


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


@pytest.mark.parametrize(
    "error, versions, description",
    [
        pytest.param(
            status_error(
                422,
                json={
                    "status": "QueryNotTraversable",
                    "schema_version": "2.0.0",
                    "biolink_version": "4.4.4",
                    "description": "Query terminated due to validation errors. See logs for more details.",
                },
            ),
            ("2.0.0", "4.4.4"),
            "Query terminated due to validation errors. See logs for more details.",
            id="retriever_error",
        ),
        pytest.param(status_error(502, content=b"<html>"), (None, None), None, id="html_error"),
        pytest.param(
            status_error(404, json={"schema_version": 2, "biolink_version": None, "description": {"a": 1}}),
            (None, None),
            None,
            id="not_text",
        ),
        pytest.param(httpx.ConnectError("refused"), (None, None), None, id="no_reply"),
    ],
)
def test_read_failed_lookup_keeps_the_reason(error, versions, description):
    lookup = read_failed_lookup(error)
    assert (lookup.schema_version, lookup.biolink_version) == versions
    assert lookup.description == description


def test_compare_lookups():
    lookup = Lookup(
        status="Success",
        ids=frozenset({"CHEBI:1", "CHEBI:2", "CHEBI:3"}),
        is_doubtful=False,
        schema_version="2.0.0",
        biolink_version=None,
        description="Execution completed, obtained 3 results in 48ms.",
        checked_on="2026-12-19",
    )
    gold_lookup = replace(lookup, ids=frozenset({"CHEBI:2", "CHEBI:4"}), checked_on="2026-12-18")
    assert compare_lookups(lookup, gold_lookup) == Retrieved(
        status="Success",
        answers=3,
        gold_answers=2,
        shared=1,
        schema_version="2.0.0",
        biolink_version=None,
        checked_on="2026-12-19",
        description="Execution completed, obtained 3 results in 48ms.",
    )


@pytest.mark.parametrize("question_id", ["q001", "q002", "q003"])
def test_examples_pass_meta_kg(question_id):
    assert check_meta_kg(gold_of(question_id), meta_kg()) == []


def with_nodes(gold, **nodes):
    return gold.model_copy(update={"nodes": {**gold.nodes, **nodes}})


def with_edge(gold, index, **changes):
    edges = list(gold.edges)
    edges[index] = edges[index].model_copy(update=changes)
    return gold.model_copy(update={"edges": edges})


def test_check_meta_kg_unknown_category():
    gold = with_nodes(gold_of("q001"), answer=GoldNode(categories=["biolink:Drugz"]))
    assert check_meta_kg(gold, meta_kg()) == ["unknown category biolink:Drugz"]


def test_check_meta_kg_unknown_category_after_a_known_one():
    gold = with_nodes(gold_of("q001"), answer=GoldNode(categories=["biolink:Drug", "biolink:Drugz"]))
    assert check_meta_kg(gold, meta_kg()) == ["unknown category biolink:Drugz"]


def test_check_meta_kg_reversed_edge_keeps_unknown_predicate_message():
    gold = with_edge(gold_of("q001"), 0, subject="start", object="answer", predicates=["biolink:treated_by"])
    assert check_meta_kg(gold, meta_kg()) == [
        "no meta graph edge for biolink:treated_by between the allowed categories"
    ]


def test_check_meta_kg_reversed_edge_with_a_known_predicate():
    gold = with_edge(gold_of("q001"), 0, subject="start", object="answer")
    assert check_meta_kg(gold, meta_kg()) == [
        "no meta graph edge for biolink:treats between the allowed categories"
    ]


def test_check_meta_kg_checks_every_predicate():
    gold = with_edge(gold_of("q001"), 0, predicates=["biolink:treats", "biolink:treated_by"])
    assert check_meta_kg(gold, meta_kg()) == [
        "no meta graph edge for biolink:treated_by between the allowed categories"
    ]


def test_check_meta_kg_checks_every_edge():
    gold = with_edge(gold_of("q003"), 1, predicates=["biolink:treated_by"])
    assert check_meta_kg(gold, meta_kg()) == [
        "no meta graph edge for biolink:treated_by between the allowed categories"
    ]


def test_check_meta_kg_wrong_object_category():
    gold = with_nodes(gold_of("q001"), start=GoldNode(ids=["MONDO:0041052"], categories=["biolink:Gene"]))
    assert check_meta_kg(gold, meta_kg()) == [
        "no meta graph edge for biolink:treats between the allowed categories"
    ]


def test_check_meta_kg_category_that_fits_no_edge():
    gold = with_nodes(gold_of("q001"), answer=GoldNode(categories=["biolink:Drug", "biolink:Disease"]))
    assert check_meta_kg(gold, meta_kg()) == ["biolink:Disease on answer fits no meta graph edge"]


def test_check_meta_kg_category_on_the_object_node_that_fits_no_edge():
    gold = with_nodes(
        gold_of("q001"),
        start=GoldNode(ids=["MONDO:0041052"], categories=["biolink:Disease", "biolink:SmallMolecule"]),
    )
    assert check_meta_kg(gold, meta_kg()) == ["biolink:SmallMolecule on start fits no meta graph edge"]


def test_check_meta_kg_first_categories_of_a_qualified_edge():
    gold = with_nodes(
        gold_of("q002"), answer=GoldNode(categories=["biolink:Disease", "biolink:ChemicalEntity"])
    )
    gold = with_edge(gold, 0, predicates=["biolink:directly_physically_interacts_with", "biolink:affects"])
    assert check_meta_kg(gold, meta_kg()) == [
        "no meta graph edge for biolink:directly_physically_interacts_with between the first categories"
    ]


DPIW = "biolink:directly_physically_interacts_with"


def gold_with(predicate, answer, start):
    gold = with_nodes(
        gold_of("q001"),
        answer=GoldNode(categories=answer),
        start=GoldNode(ids=["MONDO:0041052"], categories=start),
    )
    return with_edge(gold, 0, predicates=[predicate])


@pytest.mark.parametrize(
    "answer, start, expected",
    [
        pytest.param("biolink:Drug", "biolink:ChemicalEntity", [], id="forward_only"),
        pytest.param("biolink:ChemicalEntity", "biolink:Drug", [], id="backward_only"),
        pytest.param(
            "biolink:Drug",
            "biolink:Disease",
            [f"no meta graph edge for {DPIW} between the allowed categories"],
            id="no_direction",
        ),
    ],
)
def test_check_meta_kg_symmetric_predicate_needs_one_direction(answer, start, expected):
    assert check_meta_kg(gold_with(DPIW, [answer], [start]), meta_kg()) == expected


@pytest.mark.parametrize(
    "predicate, answer, start, expected",
    [
        pytest.param(
            DPIW, ["biolink:Drug", "biolink:ChemicalEntity"], ["biolink:Drug"], [], id="symmetric_subject"
        ),
        pytest.param(
            DPIW, ["biolink:ChemicalEntity"], ["biolink:Gene", "biolink:Drug"], [], id="symmetric_object"
        ),
        pytest.param(
            "biolink:treats",
            ["biolink:Drug", "biolink:Disease"],
            ["biolink:Disease", "biolink:Drug"],
            [
                "biolink:Disease on answer fits no meta graph edge",
                "biolink:Drug on start fits no meta graph edge",
            ],
            id="plain",
        ),
    ],
)
def test_check_meta_kg_category_fits_backward_only_when_symmetric(predicate, answer, start, expected):
    assert check_meta_kg(gold_with(predicate, answer, start), meta_kg()) == expected


@pytest.mark.parametrize(
    "predicate, answer, start, expected",
    [
        pytest.param(
            DPIW,
            ["biolink:ChemicalEntity", "biolink:Drug"],
            ["biolink:Drug", "biolink:ChemicalEntity"],
            [],
            id="symmetric",
        ),
        pytest.param(
            "biolink:treats",
            ["biolink:Disease", "biolink:Drug"],
            ["biolink:Drug", "biolink:Disease"],
            ["no meta graph edge for biolink:treats between the first categories"],
            id="plain",
        ),
    ],
)
def test_check_meta_kg_first_categories_listed_only_backward(predicate, answer, start, expected):
    gold = with_edge(
        gold_with(predicate, answer, start),
        0,
        predicates=[predicate, "biolink:affects"],
        qualifiers=[{"biolink:species_context_qualifier": "NCBITaxon:9606"}],
    )
    assert check_meta_kg(gold, meta_kg()) == expected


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
    "status, results, expected",
    [
        ("Success", 1, []),
        ("Success", 0, ["Retriever returned Success with 0 results"]),
        ("UnsupportedConstraint", 0, ["Retriever returned UnsupportedConstraint with 0 results"]),
        ("Failed", 3, ["Retriever returned Failed with 3 results"]),
    ],
)
def test_check_retriever_result(status, results, expected):
    result = RetrieverResult(status=status, results=results, schema_version="2.0.0", biolink_version="4.4.4")
    assert check_retriever_result(result) == expected


@pytest.mark.parametrize(
    "status, results, expected",
    [
        ("Success", 1, []),
        (
            "UnsupportedConstraint",
            0,
            [
                "works in one direction only, turned around "
                "Retriever returned UnsupportedConstraint with 0 results"
            ],
        ),
    ],
)
def test_check_turned_result(status, results, expected):
    result = RetrieverResult(status=status, results=results, schema_version="2.0.0", biolink_version="4.4.4")
    assert check_turned_result(result) == expected
