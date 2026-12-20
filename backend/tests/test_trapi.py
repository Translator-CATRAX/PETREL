import copy
from pathlib import Path

import pytest

from petrel.core.question import Gold, GoldEdge, GoldNode, load_questions
from petrel.core.trapi import (
    answer_node,
    as_lookup,
    choice_queries,
    gold_to_query,
    pinned_curies,
    read_qualifiers,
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


def summary(query):
    graph = query["message"]["query_graph"]
    edges = [(edge["subject"], edge["predicates"], edge["object"]) for edge in graph["edges"].values()]
    return edges, [node["categories"] for node in graph["nodes"].values()]


def test_choice_queries_take_each_link_and_each_category():
    gold = load_questions(DATA)[0].gold
    disease = ["biolink:Disease"]
    all_types = [
        "biolink:ChemicalEntity",
        "biolink:Drug",
        "biolink:SmallMolecule",
        "biolink:MolecularEntity",
        "biolink:ChemicalOrDrugOrTreatment",
    ]
    both = [("answer", ["biolink:treats", "biolink:applied_to_treat"], "start")]
    assert [(name, *summary(query)) for name, query in choice_queries(gold)] == [
        ("main query", both, [disease, all_types]),
        (
            "answer biolink:treats start",
            [("answer", ["biolink:treats"], "start")],
            [disease, all_types],
        ),
        (
            "answer biolink:applied_to_treat start",
            [("answer", ["biolink:applied_to_treat"], "start")],
            [disease, all_types],
        ),
        ("answer as biolink:ChemicalEntity", both, [disease, ["biolink:ChemicalEntity"]]),
        ("answer as biolink:Drug", both, [disease, ["biolink:Drug"]]),
        ("answer as biolink:SmallMolecule", both, [disease, ["biolink:SmallMolecule"]]),
        ("answer as biolink:MolecularEntity", both, [disease, ["biolink:MolecularEntity"]]),
        (
            "answer as biolink:ChemicalOrDrugOrTreatment",
            both,
            [disease, ["biolink:ChemicalOrDrugOrTreatment"]],
        ),
    ]


def test_choice_queries_turn_symmetric_and_inverse_links():
    gold = Gold(
        nodes={
            "disease": GoldNode(ids=["MONDO:0005148"], categories=["biolink:Disease"]),
            "gene": GoldNode(categories=["biolink:Gene", "biolink:Protein"]),
        },
        edges=[
            GoldEdge(
                subject="gene",
                object="disease",
                predicates=[
                    "biolink:gene_associated_with_condition",
                    "biolink:associated_with",
                    "biolink:genetically_associated_with",
                ],
            )
        ],
    )
    all_links = [
        (
            "gene",
            [
                "biolink:gene_associated_with_condition",
                "biolink:associated_with",
                "biolink:genetically_associated_with",
            ],
            "disease",
        )
    ]
    disease = ["biolink:Disease"]
    both_types = [disease, ["biolink:Gene", "biolink:Protein"]]
    assert [(name, *summary(query)) for name, query in choice_queries(gold)] == [
        ("main query", all_links, both_types),
        (
            "gene biolink:gene_associated_with_condition disease",
            [("gene", ["biolink:gene_associated_with_condition"], "disease")],
            both_types,
        ),
        (
            "disease biolink:condition_associated_with_gene gene",
            [("disease", ["biolink:condition_associated_with_gene"], "gene")],
            both_types,
        ),
        (
            "gene biolink:associated_with disease",
            [("gene", ["biolink:associated_with"], "disease")],
            both_types,
        ),
        (
            "disease biolink:associated_with gene",
            [("disease", ["biolink:associated_with"], "gene")],
            both_types,
        ),
        (
            "gene biolink:genetically_associated_with disease",
            [("gene", ["biolink:genetically_associated_with"], "disease")],
            both_types,
        ),
        (
            "disease biolink:genetically_associated_with gene",
            [("disease", ["biolink:genetically_associated_with"], "gene")],
            both_types,
        ),
        ("gene as biolink:Gene", all_links, [disease, ["biolink:Gene"]]),
        ("gene as biolink:Protein", all_links, [disease, ["biolink:Protein"]]),
    ]


def test_choice_queries_with_qualifiers_have_one_predicate_and_one_category():
    queries = choice_queries(load_questions(DATA)[1].gold)
    affects = [("answer", ["biolink:affects"], "start")]
    gene = ["biolink:Gene"]
    assert [(name, *summary(query)) for name, query in queries] == [
        ("main query", affects, [gene, ["biolink:ChemicalEntity"]]),
        ("answer biolink:affects start with qualifier set 2", affects, [gene, ["biolink:ChemicalEntity"]]),
        ("answer biolink:affects start with qualifier set 3", affects, [gene, ["biolink:ChemicalEntity"]]),
        ("answer biolink:affects start with qualifier set 4", affects, [gene, ["biolink:ChemicalEntity"]]),
        ("answer as biolink:Drug", affects, [gene, ["biolink:Drug"]]),
        ("answer as biolink:SmallMolecule", affects, [gene, ["biolink:SmallMolecule"]]),
        ("answer as biolink:MolecularEntity", affects, [gene, ["biolink:MolecularEntity"]]),
        (
            "answer as biolink:ChemicalOrDrugOrTreatment",
            affects,
            [gene, ["biolink:ChemicalOrDrugOrTreatment"]],
        ),
    ]
    decreased = {
        "biolink:object_aspect_qualifier": "activity_or_abundance",
        "biolink:object_direction_qualifier": "decreased",
    }
    less_active = decreased | {"biolink:object_aspect_qualifier": "activity"}
    causes = {"biolink:qualified_predicate": "biolink:causes"}
    assert [
        query["message"]["query_graph"]["edges"]["e0"]["constraints"]["qualifiers"] for _, query in queries
    ] == [[decreased], [decreased | causes], [less_active], [less_active | causes], *[[decreased]] * 4]


def test_choice_queries_combine_the_links_of_two_edges():
    gold = Gold(
        nodes={
            "start": GoldNode(ids=["MONDO:0004976"], categories=["biolink:Disease"]),
            "gene": GoldNode(categories=["biolink:Gene"]),
            "answer": GoldNode(categories=["biolink:SmallMolecule", "biolink:ChemicalEntity"]),
        },
        edges=[
            GoldEdge(subject="gene", object="start", predicates=["biolink:gene_associated_with_condition"]),
            GoldEdge(
                subject="answer", object="gene", predicates=["biolink:directly_physically_interacts_with"]
            ),
        ],
    )
    queries = dict(choice_queries(gold))
    assert list(queries) == [
        "main query",
        "gene biolink:gene_associated_with_condition start"
        " and gene biolink:directly_physically_interacts_with answer",
        "start biolink:condition_associated_with_gene gene"
        " and answer biolink:directly_physically_interacts_with gene",
        "start biolink:condition_associated_with_gene gene"
        " and gene biolink:directly_physically_interacts_with answer",
        "answer as biolink:SmallMolecule",
        "answer as biolink:ChemicalEntity",
    ]
    both_turned = (
        "start biolink:condition_associated_with_gene gene"
        " and gene biolink:directly_physically_interacts_with answer"
    )
    assert summary(queries[both_turned]) == (
        [
            ("start", ["biolink:condition_associated_with_gene"], "gene"),
            ("gene", ["biolink:directly_physically_interacts_with"], "answer"),
        ],
        [["biolink:Disease"], ["biolink:Gene"], ["biolink:SmallMolecule", "biolink:ChemicalEntity"]],
    )


def test_choice_queries_do_not_turn_a_link_with_qualifiers():
    gold = load_questions(DATA)[0].gold
    edge = gold.edges[0].model_copy(
        update={
            "predicates": [
                "biolink:directly_physically_interacts_with",
                "biolink:gene_associated_with_condition",
            ],
            "qualifiers": [{"biolink:causal_mechanism_qualifier": "inhibition"}],
        }
    )
    queries = choice_queries(gold.model_copy(update={"edges": [edge]}))
    interacts = [("answer", ["biolink:directly_physically_interacts_with"], "start")]
    assert [(name, summary(query)[0]) for name, query in queries] == [
        ("main query", interacts),
        (
            "answer biolink:gene_associated_with_condition start with qualifier set 1",
            [("answer", ["biolink:gene_associated_with_condition"], "start")],
        ),
        ("answer as biolink:Drug", interacts),
        ("answer as biolink:SmallMolecule", interacts),
        ("answer as biolink:MolecularEntity", interacts),
        ("answer as biolink:ChemicalOrDrugOrTreatment", interacts),
    ]


def test_gold_to_query_q003_has_two_edges():
    gold = load_questions(DATA)[2].gold
    edges = gold_to_query(gold)["message"]["query_graph"]["edges"]
    assert list(edges) == ["e0", "e1"]
    assert (edges["e0"]["subject"], edges["e0"]["object"]) == ("middle", "start")
    assert (edges["e1"]["subject"], edges["e1"]["object"]) == ("answer", "middle")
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
