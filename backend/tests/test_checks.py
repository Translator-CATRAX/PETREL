import json
from pathlib import Path

import pytest

from ploverai.core.checks import (
    RetrieverResult,
    check_ids,
    check_meta_kg,
    parse_meta_kg,
    parse_retriever_result,
    preferred_ids,
)
from ploverai.core.question import GoldNode, load_questions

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


@pytest.mark.parametrize("question_id", ["q001", "q002", "q003"])
def test_examples_pass_meta_kg(question_id):
    assert check_meta_kg(gold_of(question_id), meta_kg()) == []


def test_check_meta_kg_problems():
    gold = gold_of("q001")
    bad_category = gold.model_copy(
        update={"nodes": {**gold.nodes, "answer": GoldNode(categories=["biolink:Drugz"])}}
    )
    assert check_meta_kg(bad_category, meta_kg()) == ["unknown category biolink:Drugz"]
    reversed_edge = gold.edges[0].model_copy(
        update={"subject": "start", "object": "answer", "predicates": ["biolink:treated_by"]}
    )
    assert check_meta_kg(gold.model_copy(update={"edges": [reversed_edge]}), meta_kg()) == [
        "no meta graph edge for biolink:treated_by between the allowed categories"
    ]


def test_check_meta_kg_either_direction_needs_both_directions():
    gold = gold_of("q001")
    edge = gold.edges[0].model_copy(update={"either_direction": True})
    assert check_meta_kg(gold.model_copy(update={"edges": [edge]}), meta_kg()) == [
        "no meta graph edge for biolink:treats between the allowed categories"
    ]


def test_check_ids():
    gold = gold_of("q001")
    recorded = preferred_ids(load("nodenorm_response.json"))
    assert check_ids(gold, {"MONDO:0041052": "MONDO:0041052"}) == []
    umls = gold.model_copy(
        update={
            "nodes": {**gold.nodes, "start": GoldNode(ids=["UMLS:C0032768"], categories=["biolink:Disease"])}
        }
    )
    assert check_ids(umls, recorded) == ["UMLS:C0032768 normalizes to MONDO:0041052, use the preferred ID"]
    unknown = gold.model_copy(
        update={
            "nodes": {**gold.nodes, "start": GoldNode(ids=["MONDO:9999999"], categories=["biolink:Disease"])}
        }
    )
    assert check_ids(unknown, recorded) == ["MONDO:9999999 is unknown to Node Normalization"]
