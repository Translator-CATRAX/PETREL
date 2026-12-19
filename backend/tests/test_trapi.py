from pathlib import Path

import pytest

from ploverai.core.question import Gold, GoldEdge, GoldNode, load_questions
from ploverai.core.trapi import gold_to_query, pinned_curies, read_qualifiers, unknown_keys

DATA = Path(__file__).parent / "data" / "questions"


def test_gold_to_query_q002():
    gold = load_questions(DATA)[1].gold
    assert gold_to_query(gold) == {
        "message": {
            "query_graph": {
                "nodes": {
                    "start": {"ids": ["NCBIGene:7157"], "categories": ["biolink:Gene"]},
                    "answer": {"categories": ["biolink:ChemicalEntity"]},
                },
                "edges": {
                    "e0": {
                        "subject": "answer",
                        "object": "start",
                        "predicates": ["biolink:affects"],
                        "constraints": {
                            "qualifiers": [
                                {
                                    "biolink:object_aspect_qualifier": "activity_or_abundance",
                                    "biolink:object_direction_qualifier": "decreased",
                                }
                            ]
                        },
                    }
                },
            }
        }
    }


def test_gold_to_query_q003_has_two_edges():
    gold = load_questions(DATA)[2].gold
    edges = gold_to_query(gold)["message"]["query_graph"]["edges"]
    assert list(edges) == ["e0", "e1"]
    assert (edges["e0"]["subject"], edges["e0"]["object"]) == ("gene", "start")
    assert (edges["e1"]["subject"], edges["e1"]["object"]) == ("answer", "gene")
    assert "constraints" not in edges["e0"]
    assert "constraints" not in edges["e1"]


def test_gold_to_query_cuts_only_the_edge_with_qualifiers():
    gold = Gold(
        nodes={
            "start": GoldNode(ids=["NCBIGene:7157"], categories=["biolink:Gene", "biolink:Protein"]),
            "middle": GoldNode(categories=["biolink:Drug", "biolink:SmallMolecule"]),
            "answer": GoldNode(categories=["biolink:Disease", "biolink:PhenotypicFeature"]),
        },
        edges=[
            GoldEdge(
                subject="middle",
                object="start",
                predicates=["biolink:affects", "biolink:regulates"],
                qualifiers={"biolink:object_direction_qualifier": "decreased"},
            ),
            GoldEdge(
                subject="middle",
                object="answer",
                predicates=["biolink:treats", "biolink:ameliorates_condition"],
            ),
        ],
    )
    assert gold_to_query(gold) == {
        "message": {
            "query_graph": {
                "nodes": {
                    "start": {"categories": ["biolink:Gene"], "ids": ["NCBIGene:7157"]},
                    "middle": {"categories": ["biolink:Drug"]},
                    "answer": {"categories": ["biolink:Disease", "biolink:PhenotypicFeature"]},
                },
                "edges": {
                    "e0": {
                        "subject": "middle",
                        "object": "start",
                        "predicates": ["biolink:affects"],
                        "constraints": {"qualifiers": [{"biolink:object_direction_qualifier": "decreased"}]},
                    },
                    "e1": {
                        "subject": "middle",
                        "object": "answer",
                        "predicates": ["biolink:treats", "biolink:ameliorates_condition"],
                    },
                },
            }
        }
    }


@pytest.mark.parametrize(
    "qedge, expected",
    [
        ({"subject": "a", "object": "b"}, {}),
        ({"subject": "a", "object": "b", "constraints": {"qualifiers": []}}, {}),
        (
            {
                "subject": "a",
                "object": "b",
                "constraints": {"qualifiers": [{"biolink:object_direction_qualifier": "increased"}]},
            },
            {"biolink:object_direction_qualifier": "increased"},
        ),
        (
            {
                "subject": "a",
                "object": "b",
                "constraints": {
                    "qualifiers": [
                        {"biolink:object_direction_qualifier": "increased"},
                        {"biolink:object_direction_qualifier": "decreased"},
                    ]
                },
            },
            None,
        ),
        (
            {
                "subject": "a",
                "object": "b",
                "qualifier_constraints": [
                    {
                        "qualifier_set": [
                            {
                                "qualifier_type_id": "biolink:object_direction_qualifier",
                                "qualifier_value": "increased",
                            }
                        ]
                    }
                ],
            },
            {},
        ),
    ],
)
def test_read_qualifiers(qedge, expected):
    assert read_qualifiers(qedge) == expected


def test_pinned_curies():
    query = {
        "message": {
            "query_graph": {
                "nodes": {
                    "a": {"ids": ["UMLS:C0032768", "MONDO:0041052"]},
                    "b": {"categories": ["biolink:Drug"]},
                    "c": {"ids": ["MONDO:0041052"]},
                },
                "edges": {},
            }
        }
    }
    assert pinned_curies(query) == ["UMLS:C0032768", "MONDO:0041052"]


def test_unknown_keys():
    gold = load_questions(DATA)[1].gold
    assert unknown_keys(gold_to_query(gold)) == []
    query = {
        "message": {
            "query_graph": {
                "nodes": {"n1": {"category": "biolink:Drug"}},
                "edges": {
                    "e0": {"subject": "n1", "object": "n2", "qualifier_constraints": []},
                    "e1": {
                        "subject": "n1",
                        "object": "n2",
                        "constraints": {"qualifiers": [], "qualifier_constraints": []},
                    },
                },
            }
        }
    }
    assert unknown_keys(query) == [
        "error.ploverai.unknown_key: edges.e0.qualifier_constraints",
        "error.ploverai.unknown_key: edges.e1.constraints.qualifier_constraints",
        "error.ploverai.unknown_key: nodes.n1.category",
    ]
