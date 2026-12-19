from pathlib import Path

import httpx
import pytest

from ploverai.clients.nodenorm import get_normalized_nodes
from ploverai.clients.retriever import get_meta_kg, post_query
from ploverai.clients.validator import trapi_errors
from ploverai.core.checks import parse_meta_kg, parse_retriever_result, preferred_ids
from ploverai.core.question import load_questions
from ploverai.core.trapi import gold_to_query

Q001 = load_questions(Path(__file__).parent / "data" / "questions")[0].gold


@pytest.fixture
def client():
    with httpx.Client(timeout=60) as client:
        yield client


@pytest.mark.live
def test_nodenorm_live(client):
    assert preferred_ids(get_normalized_nodes(["UMLS:C0032768"], client)) == {
        "UMLS:C0032768": "MONDO:0041052"
    }


@pytest.mark.live
def test_validator_live():
    query = gold_to_query(Q001)
    assert trapi_errors(query) == []
    query["message"]["query_graph"]["nodes"]["answer"]["categories"] = ["biolink:Drugz"]
    assert "error.query_graph.node.category.unknown" in trapi_errors(query)
    assert "critical.trapi.validation" in trapi_errors({})


@pytest.mark.live
def test_retriever_live(client):
    result = parse_retriever_result(post_query(gold_to_query(Q001), client))
    assert result.status == "Success"
    assert result.results > 0
    assert result.schema_version == "2.0.0"


@pytest.mark.live
def test_meta_kg_live(client):
    meta_kg = parse_meta_kg(get_meta_kg(client))
    assert ("biolink:Gene", "biolink:gene_associated_with_condition", "biolink:Disease") in meta_kg.triples
