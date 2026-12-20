from copy import deepcopy
from typing import Any

from petrel.core.question import Gold

TRAPI_VERSION = "2.0.0"
BIOLINK_VERSION = "4.4.4"

QNODE_KEYS = {"categories", "constraints", "ids", "member_ids", "set_interpretation"}
QEDGE_KEYS = {"constraints", "knowledge_type", "object", "predicates", "subject"}
EDGE_CONSTRAINT_KEYS = {"agent_type", "attributes", "knowledge_level", "qualifiers", "sources"}

# The predicates in Retriever's meta graph that bmt calls symmetric, and genetically_associated_with, which
# the meta graph leaves out but Retriever answers. A live test checks them against Biolink.
SYMMETRIC_PREDICATES = {
    "biolink:associated_with",
    "biolink:close_match",
    "biolink:coexists_with",
    "biolink:colocalizes_with",
    "biolink:correlated_with",
    "biolink:directly_physically_interacts_with",
    "biolink:genetic_association",
    "biolink:genetically_associated_with",
    "biolink:interacts_with",
    "biolink:negatively_correlated_with",
    "biolink:orthologous_to",
    "biolink:physically_interacts_with",
    "biolink:positively_correlated_with",
    "biolink:related_to",
}

# Each of the two says the same as the other with subject and object swapped
INVERSE_PREDICATES = {
    "biolink:gene_associated_with_condition": "biolink:condition_associated_with_gene",
    "biolink:condition_associated_with_gene": "biolink:gene_associated_with_condition",
}


def gold_to_query(gold: Gold) -> dict[str, Any]:
    one_category = {end for edge in gold.edges if edge.qualifiers for end in (edge.subject, edge.object)}
    nodes: dict[str, Any] = {}
    for name, node in gold.nodes.items():
        nodes[name] = {"categories": node.categories[:1] if name in one_category else node.categories}
        if node.ids:
            nodes[name]["ids"] = node.ids
    edges: dict[str, Any] = {}
    for index, edge in enumerate(gold.edges):
        qedge: dict[str, Any] = {
            "subject": edge.subject,
            "object": edge.object,
            "predicates": edge.predicates[:1] if edge.qualifiers else edge.predicates,
        }
        if edge.qualifiers:
            qedge["constraints"] = {"qualifiers": [dict(sorted(edge.qualifiers[0].items()))]}
        edges[f"e{index}"] = qedge
    return {"message": {"query_graph": {"nodes": nodes, "edges": edges}}}


def gold_to_queries(gold: Gold) -> list[tuple[str, dict[str, Any]]]:
    # Every set of qualifiers gets its own query, with a name for error messages. The main query has none.
    queries = [("", gold_to_query(gold))]
    for index, edge in enumerate(gold.edges):
        for number, qualifiers in enumerate(edge.qualifiers[1:], start=2):
            query = gold_to_query(gold)
            qedge = query["message"]["query_graph"]["edges"][f"e{index}"]
            qedge["constraints"] = {"qualifiers": [dict(sorted(qualifiers.items()))]}
            queries.append((f"edge {index + 1}, qualifier set {number}: ", query))
    return queries


def turned_queries(gold: Gold) -> list[tuple[str, dict[str, Any]]]:
    queries = []
    for index, edge in enumerate(gold.edges):
        if edge.qualifiers:
            continue
        for predicate in edge.predicates:
            if predicate in SYMMETRIC_PREDICATES:
                query = gold_to_query(gold)
                query["message"]["query_graph"]["edges"][f"e{index}"] = {
                    "subject": edge.object,
                    "object": edge.subject,
                    "predicates": [predicate],
                }
                queries.append((f"edge {index + 1}, {predicate}: ", query))
    return queries


def read_qualifiers(qedge: dict[str, Any]) -> list[dict[str, str]]:
    qualifiers: list[dict[str, str]] = qedge.get("constraints", {}).get("qualifiers", [])
    return qualifiers


def unknown_keys(query: dict[str, Any]) -> list[str]:
    graph = query["message"]["query_graph"]
    codes = [
        f"error.petrel.unknown_key: {kind}.{name}.{key}"
        for kind, allowed in (("nodes", QNODE_KEYS), ("edges", QEDGE_KEYS))
        for name, item in graph.get(kind, {}).items()
        for key in item
        if key not in allowed
    ]
    codes += [
        f"error.petrel.unknown_key: edges.{name}.constraints.{key}"
        for name, qedge in graph.get("edges", {}).items()
        for key in qedge.get("constraints", {})
        if key not in EDGE_CONSTRAINT_KEYS
    ]
    return sorted(codes)


def pinned_curies(query: dict[str, Any]) -> list[str]:
    nodes = query["message"]["query_graph"]["nodes"].values()
    return list(dict.fromkeys(curie for node in nodes for curie in node.get("ids", [])))


def answer_node(query: dict[str, Any]) -> str | None:
    graph = query["message"]["query_graph"]
    nodes = graph["nodes"]
    edges = graph.get("edges", {}).values()
    pinned = [name for name, node in nodes.items() if node.get("ids")]
    if len(nodes) not in (2, 3) or len(edges) != len(nodes) - 1 or len(pinned) != 1:
        return None
    neighbors: dict[str, set[str]] = {name: set() for name in nodes}
    for edge in edges:
        if edge["subject"] not in nodes or edge["object"] not in nodes:
            return None
        neighbors[edge["subject"]].add(edge["object"])
        neighbors[edge["object"]].add(edge["subject"])
    if len(neighbors[pinned[0]]) != 1:
        return None
    walk = [pinned[0]]
    while next_nodes := [name for name in neighbors[walk[-1]] if name not in walk]:
        walk.append(next_nodes[0])
    return walk[-1] if len(walk) == len(nodes) else None


def with_preferred_ids(query: dict[str, Any], preferred: dict[str, str | None]) -> dict[str, Any]:
    swapped = deepcopy(query)
    for node in swapped["message"]["query_graph"]["nodes"].values():
        if node.get("ids"):
            node["ids"] = list(dict.fromkeys(preferred.get(curie) or curie for curie in node["ids"]))
    return swapped


def as_lookup(query: dict[str, Any]) -> dict[str, Any]:
    lookup = deepcopy(query)
    for edge in lookup["message"]["query_graph"].get("edges", {}).values():
        if edge.get("knowledge_type") == "inferred":
            edge["knowledge_type"] = "lookup"
    return lookup
