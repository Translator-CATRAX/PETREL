import copy

import pytest

from petrel_core.trapi import (
    answer_node,
    as_lookup,
    pinned_curies,
    read_qualifiers,
    with_preferred_ids,
)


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
