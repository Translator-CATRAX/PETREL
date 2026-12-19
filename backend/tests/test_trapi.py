import copy
from pathlib import Path

import pytest

from petrel.core.question import Gold, GoldEdge, GoldNode, load_questions
from petrel.core.trapi import (
    answer_node,
    as_lookup,
    gold_to_queries,
    gold_to_query,
    pinned_curies,
    read_qualifiers,
    turned_queries,
    unknown_keys,
    with_preferred_ids,
)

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


def test_gold_to_queries_makes_one_query_for_each_set():
    gold = load_questions(DATA)[1].gold
    (main_name, main), (second_name, second) = gold_to_queries(gold)
    assert (main_name, second_name) == ("", "edge 1, qualifier set 2: ")
    assert main == gold_to_query(gold)
    assert second["message"]["query_graph"]["nodes"] == main["message"]["query_graph"]["nodes"]
    assert second["message"]["query_graph"]["edges"]["e0"]["constraints"] == {
        "qualifiers": [
            {
                "biolink:object_aspect_qualifier": "activity_or_abundance",
                "biolink:object_direction_qualifier": "decreased",
                "biolink:qualified_predicate": "biolink:causes",
            }
        ]
    }


def test_gold_to_queries_without_qualifiers():
    gold = load_questions(DATA)[2].gold
    assert gold_to_queries(gold) == [("", gold_to_query(gold))]


def test_turned_queries():
    gold = load_questions(DATA)[2].gold
    mixed = gold.edges[1].model_copy(
        update={
            "predicates": [
                "biolink:directly_physically_interacts_with",
                "biolink:affects",
                "biolink:interacts_with",
            ]
        }
    )
    gold = gold.model_copy(update={"edges": [gold.edges[0], mixed]})
    queries = turned_queries(gold)
    assert [name for name, _ in queries] == [
        "edge 2, biolink:directly_physically_interacts_with: ",
        "edge 2, biolink:interacts_with: ",
    ]
    graph = queries[1][1]["message"]["query_graph"]
    assert graph["nodes"] == gold_to_query(gold)["message"]["query_graph"]["nodes"]
    assert graph["edges"] == {
        "e0": {
            "subject": "gene",
            "object": "start",
            "predicates": ["biolink:gene_associated_with_condition"],
        },
        "e1": {"subject": "gene", "object": "answer", "predicates": ["biolink:interacts_with"]},
    }


def test_turned_queries_leaves_out_an_edge_with_qualifiers():
    gold = load_questions(DATA)[2].gold
    qualified = gold.edges[1].model_copy(
        update={"qualifiers": [{"biolink:causal_mechanism_qualifier": "inhibition"}]}
    )
    assert turned_queries(gold.model_copy(update={"edges": [gold.edges[0], qualified]})) == []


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
                qualifiers=[{"biolink:object_direction_qualifier": "decreased"}],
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
        ({"subject": "a", "object": "b"}, []),
        ({"subject": "a", "object": "b", "constraints": {"knowledge_level": {}}}, []),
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
            [
                {"biolink:object_direction_qualifier": "increased"},
                {"biolink:object_direction_qualifier": "decreased"},
            ],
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
            [],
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
        "error.petrel.unknown_key: edges.e0.qualifier_constraints",
        "error.petrel.unknown_key: edges.e1.constraints.qualifier_constraints",
        "error.petrel.unknown_key: nodes.n1.category",
    ]


def chain(nodes, edges):
    return {"message": {"query_graph": {"nodes": nodes, "edges": edges}}}


PINNED = {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]}
OPEN = {"categories": ["biolink:SmallMolecule"]}


@pytest.mark.parametrize(
    "query, expected",
    [
        pytest.param(
            chain({"a": OPEN, "b": PINNED}, {"e": {"subject": "a", "object": "b"}}), "a", id="one_hop"
        ),
        pytest.param(
            chain(
                {"far": OPEN, "x": PINNED, "mid": OPEN},
                {"e1": {"subject": "mid", "object": "far"}, "e0": {"subject": "x", "object": "mid"}},
            ),
            "far",
            id="two_hops_odd_names",
        ),
        pytest.param(
            chain(
                {"a": OPEN, "b": PINNED, "c": OPEN},
                {"e0": {"subject": "a", "object": "b"}, "e1": {"subject": "b", "object": "c"}},
            ),
            None,
            id="pinned_in_the_middle",
        ),
        pytest.param(
            chain({"a": PINNED, "b": PINNED}, {"e": {"subject": "a", "object": "b"}}),
            None,
            id="two_pinned",
        ),
        pytest.param(
            chain(
                {"a": OPEN, "b": {"ids": [], "categories": ["biolink:Disease"]}},
                {"e": {"subject": "a", "object": "b"}},
            ),
            None,
            id="no_pinned",
        ),
        pytest.param(
            {"message": {"query_graph": {"nodes": {"a": OPEN, "b": PINNED}}}}, None, id="no_edges_key"
        ),
        pytest.param(
            chain(
                {"a": PINNED, "b": OPEN, "c": OPEN},
                {"e0": {"subject": "a", "object": "b"}, "e1": {"subject": "b", "object": "a"}},
            ),
            None,
            id="two_edges_between_the_same_nodes",
        ),
    ],
)
def test_answer_node(query, expected):
    assert answer_node(query) == expected


def test_as_lookup():
    query = chain(
        {"a": PINNED, "b": OPEN},
        {
            "e0": {"subject": "b", "object": "a", "knowledge_type": "inferred"},
            "e1": {"subject": "b", "object": "a", "knowledge_type": "lookup"},
            "e2": {"subject": "b", "object": "a"},
        },
    )
    before = copy.deepcopy(query)
    edges = as_lookup(query)["message"]["query_graph"]["edges"]
    assert [edge.get("knowledge_type") for edge in edges.values()] == ["lookup", "lookup", None]
    assert query == before


def test_with_preferred_ids():
    query = chain(
        {"a": {"ids": ["UMLS:C0032768", "MONDO:0041052", "MONDO:9999999"]}, "b": OPEN},
        {"e": {"subject": "b", "object": "a"}},
    )
    before = copy.deepcopy(query)
    normalized = {"UMLS:C0032768": "MONDO:0041052", "MONDO:0041052": "MONDO:0041052", "MONDO:9999999": None}
    nodes = with_preferred_ids(query, normalized)["message"]["query_graph"]["nodes"]
    assert nodes == {"a": {"ids": ["MONDO:0041052", "MONDO:9999999"]}, "b": OPEN}
    assert query == before
