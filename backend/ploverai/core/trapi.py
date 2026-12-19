from typing import Any

from ploverai.core.question import Gold

TRAPI_VERSION = "2.0.0"
BIOLINK_VERSION = "4.4.4"

QNODE_KEYS = {"categories", "constraints", "ids", "member_ids", "set_interpretation"}
QEDGE_KEYS = {"constraints", "knowledge_type", "object", "predicates", "subject"}


def gold_to_query(gold: Gold) -> dict[str, Any]:
    nodes: dict[str, Any] = {}
    for name, node in gold.nodes.items():
        nodes[name] = {"categories": node.categories}
        if node.ids:
            nodes[name]["ids"] = node.ids
    edges: dict[str, Any] = {}
    for index, edge in enumerate(gold.edges):
        qedge: dict[str, Any] = {
            "subject": edge.subject,
            "object": edge.object,
            "predicates": edge.predicates,
        }
        if edge.qualifiers:
            qedge["constraints"] = {"qualifiers": [dict(sorted(edge.qualifiers.items()))]}
        edges[f"e{index}"] = qedge
    return {"message": {"query_graph": {"nodes": nodes, "edges": edges}}}


def read_qualifiers(qedge: dict[str, Any]) -> dict[str, str] | None:
    qualifiers = qedge.get("constraints", {}).get("qualifiers") or []
    if len(qualifiers) > 1:
        return None
    return dict(qualifiers[0]) if qualifiers else {}


def unknown_keys(query: dict[str, Any]) -> list[str]:
    graph = query["message"]["query_graph"]
    codes = [
        f"error.ploverai.unknown_key: {kind}.{name}.{key}"
        for kind, allowed in (("nodes", QNODE_KEYS), ("edges", QEDGE_KEYS))
        for name, item in graph.get(kind, {}).items()
        for key in item
        if key not in allowed
    ]
    return sorted(codes)


def pinned_curies(query: dict[str, Any]) -> list[str]:
    nodes = query["message"]["query_graph"]["nodes"].values()
    return list(dict.fromkeys(curie for node in nodes for curie in node.get("ids", [])))
