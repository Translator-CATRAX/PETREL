import json
from pathlib import Path

import httpx
import pytest

from petrel.core.checks import (
    RetrieverResult,
    categories_by_id,
    check_golds_in_use,
    check_ids,
    check_meta_kg,
    check_pinned_categories,
    check_retriever_result,
    parse_meta_kg,
    parse_retriever_result,
    preferred_ids,
    read_answer_ids,
    read_failed_lookup,
    read_lookup,
)
from petrel.core.question import GoldNode, load_questions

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
        ("UnsupportedConstraint", False),
        ("QueryNotTraversable", False),
    ],
)
def test_read_lookup_doubts_only_failed(status, expected):
    lookup = read_lookup(load("retriever_response.json") | {"status": status}, "answer")
    assert (lookup.status, len(lookup.ids), lookup.is_doubtful) == (status, 16, expected)


REQUEST = httpx.Request("POST", "https://retriever.example/query")


def status_error(code, **body):
    response = httpx.Response(code, request=REQUEST, **body)
    return httpx.HTTPStatusError(str(code), request=REQUEST, response=response)


@pytest.mark.parametrize(
    "error, status, expected",
    [
        (status_error(422), "HTTP 422", False),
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


def test_check_meta_kg_either_direction_needs_both_directions():
    gold = with_edge(gold_of("q001"), 0, either_direction=True)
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


def dpiw_gold(answer, start, either_direction, qualifiers=None):
    gold = with_nodes(
        gold_of("q001"),
        answer=GoldNode(categories=answer),
        start=GoldNode(ids=["MONDO:0041052"], categories=start),
    )
    return with_edge(
        gold, 0, predicates=[DPIW], either_direction=either_direction, qualifiers=qualifiers or {}
    )


@pytest.mark.parametrize(
    "answer, start, either_direction, expected",
    [
        (
            ["biolink:Drug", "biolink:ChemicalEntity"],
            ["biolink:Drug"],
            False,
            ["biolink:ChemicalEntity on answer fits no meta graph edge"],
        ),
        (["biolink:Drug", "biolink:ChemicalEntity"], ["biolink:Drug"], True, []),
        (
            ["biolink:ChemicalEntity"],
            ["biolink:Gene", "biolink:Drug"],
            False,
            ["biolink:Drug on start fits no meta graph edge"],
        ),
        (["biolink:ChemicalEntity"], ["biolink:Gene", "biolink:Drug"], True, []),
    ],
)
def test_check_meta_kg_category_fit_with_one_direction_only(answer, start, either_direction, expected):
    assert check_meta_kg(dpiw_gold(answer, start, either_direction), meta_kg()) == expected


def test_check_meta_kg_first_categories_need_the_forward_triple():
    gold = dpiw_gold(
        ["biolink:ChemicalEntity", "biolink:Drug"],
        ["biolink:Drug"],
        True,
        {"biolink:species_context_qualifier": "NCBITaxon:9606"},
    )
    assert check_meta_kg(gold, meta_kg()) == [f"no meta graph edge for {DPIW} between the first categories"]


def test_check_meta_kg_first_object_category_breaks_the_first_categories_rule():
    gold = dpiw_gold(
        ["biolink:ChemicalEntity", "biolink:Gene"],
        ["biolink:Drug", "biolink:Gene"],
        False,
        {"biolink:species_context_qualifier": "NCBITaxon:9606"},
    )
    assert check_meta_kg(gold, meta_kg()) == [f"no meta graph edge for {DPIW} between the first categories"]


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
