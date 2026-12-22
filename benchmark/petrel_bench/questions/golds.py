from collections.abc import Iterator
from itertools import product
from typing import Any

from petrel_bench.questions.question import Gold, GoldEdge
from petrel_core.trapi import INVERSE_PREDICATES, SYMMETRIC_PREDICATES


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


def right_links(edge: GoldEdge) -> Iterator[tuple[str, dict[str, Any]]]:
    for predicate in edge.right_predicates:
        ways = [(edge.subject, predicate, edge.object)]
        turned = predicate if predicate in SYMMETRIC_PREDICATES else INVERSE_PREDICATES.get(predicate)
        if turned and not edge.qualifiers:
            ways.append((edge.object, turned, edge.subject))
        for subject, link, object_ in ways:
            name = f"{subject} {link} {object_}"
            qedge = {"subject": subject, "object": object_, "predicates": [link]}
            if not edge.qualifiers:
                yield name, qedge
            for number, qualifiers in enumerate(edge.qualifiers, start=1):
                yield (
                    f"{name} with qualifier set {number}",
                    {**qedge, "constraints": {"qualifiers": [qualifiers]}},
                )


def choice_queries(gold: Gold) -> list[tuple[str, dict[str, Any]]]:
    choices = [("main query", gold_to_query(gold))]
    for links in product(*(right_links(edge) for edge in gold.edges)):
        query = gold_to_query(gold)
        query["message"]["query_graph"]["edges"] = {
            f"e{index}": qedge for index, (_, qedge) in enumerate(links)
        }
        choices.append((" and ".join(name for name, _ in links), query))
    for node_name, node in gold.nodes.items():
        if node.ids:
            continue
        for category in node.categories:
            query = gold_to_query(gold)
            query["message"]["query_graph"]["nodes"][node_name]["categories"] = [category]
            choices.append((f"{node_name} as {category}", query))
    # Two choices can be the same query, such as the main one and the only link
    different: list[tuple[str, dict[str, Any]]] = []
    for name, query in choices:
        if all(query != other for _, other in different):
            different.append((name, query))
    return different
