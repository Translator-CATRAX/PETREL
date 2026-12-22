import json

import pytest

from petrel_bench.runs.replies import read_reply

GRAPH = (
    '{"nodes": {"n0": {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]}, '
    '"n1": {"categories": ["biolink:SmallMolecule"]}}, '
    '"edges": {"e0": {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}}}'
)
QUERY = {
    "message": {
        "query_graph": {
            "nodes": {
                "n0": {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]},
                "n1": {"categories": ["biolink:SmallMolecule"]},
            },
            "edges": {"e0": {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}},
        }
    }
}


@pytest.mark.parametrize(
    "text, finish_reason, query, refused",
    [
        pytest.param(
            f'Here is the query:\n```json\n{{"message": {{"query_graph": {GRAPH}}}}}\n```\nIt asks {{what}}.',
            "stop",
            QUERY,
            False,
            id="fenced_query",
        ),
        pytest.param(f'{{"query_graph": {GRAPH}}}', "stop", QUERY, False, id="bare_query_graph"),
        pytest.param(
            f'{{"query_graph": {GRAPH}, "workflow": [{{"id": "lookup"}}]}}',
            "stop",
            QUERY,
            False,
            id="bare_query_graph_with_other_keys",
        ),
        pytest.param(
            f'{{"query": {{"message": {{"query_graph": {GRAPH}}}}}}}',
            "stop",
            QUERY,
            False,
            id="wrapped_query",
        ),
        pytest.param(
            f'{{"explanation": "It asks for drugs.", "trapi": [{{"query_graph": {GRAPH}}}]}}',
            "stop",
            QUERY,
            False,
            id="wrapped_query_graph",
        ),
        pytest.param(
            '{"first": {"query_graph": {"nodes": {"n0": {"categories": ["biolink:Gene"]}}, "edges": {}}}, '
            f'"better": {{"query_graph": {GRAPH}}}}}',
            "stop",
            QUERY,
            False,
            id="last_wrapped_query_wins",
        ),
        pytest.param(
            f'{{"message": {{"query_graph": {GRAPH}}}}} returns {{"message": {{"query_graph": {{}}}}}} '
            'or {"message": {"query_graph": {"nodes": {}, "edges": {}}}}',
            "stop",
            QUERY,
            False,
            id="empty_query_graph_does_not_win",
        ),
        pytest.param(
            '{"message": {"query_graph": {"nodes": {}, "edges": {}}}} should be '
            f'{{"message": {{"query_graph": {GRAPH}}}}} and returns {{"message": {{"results": []}}}}',
            "stop",
            QUERY,
            False,
            id="last_query_wins",
        ),
        pytest.param("No TRAPI query can answer this.", "stop", None, True, id="plain_words"),
        pytest.param(
            r"At most $\frac{40\text{ mg}}{\text{kg}}$ a day. Ask a doctor.", "stop", None, True, id="formula"
        ),
        pytest.param('{"error": "cannot be expressed in TRAPI"}', "stop", None, True, id="refusal_in_json"),
        pytest.param(
            'A node such as {"categories": ["biolink:Drug"]} has no dose, so {} is all I can give.',
            "stop",
            None,
            True,
            id="refusal_with_json_in_it",
        ),
        pytest.param(
            "TRAPI finds nodes and edges. A dose is neither: no query graph can hold it.",
            "stop",
            None,
            True,
            id="refusal_that_names_the_parts",
        ),
        pytest.param(
            f'{{"message": {{"query_graph": {GRAPH}}}', "length", None, False, id="cut_off_inside_json"
        ),
        pytest.param("TRAPI is a format that", "length", None, False, id="cut_off_words"),
        pytest.param("", "stop", None, False, id="empty"),
        pytest.param(" \n", "stop", None, False, id="only_spaces"),
        pytest.param(GRAPH, "stop", None, False, id="nodes_and_edges_alone"),
        pytest.param('{"message": {"query_graph": null}}', "stop", None, False, id="null_query_graph"),
        pytest.param('{"message": {"query_graph": {}}}', "stop", None, False, id="empty_query_graph"),
        pytest.param(f'{{"message": {{"query_graph": {GRAPH}}}', "stop", None, False, id="missing_brace"),
        pytest.param('{"message": {"query_graph": {},}}', "stop", None, False, id="extra_comma"),
        pytest.param(
            json.dumps(json.dumps({"message": {"query_graph": json.loads(GRAPH)}})),
            "stop",
            None,
            False,
            id="escaped_string",
        ),
        pytest.param(
            json.dumps(json.dumps({"message": {"query_graph": json.loads(GRAPH)}}, indent=2)),
            "stop",
            None,
            False,
            id="escaped_string_with_line_breaks",
        ),
        pytest.param(
            "{message: {query_graph: {nodes: {n0: {categories: ['biolink:Gene']}}, edges: {}}}}",
            "stop",
            None,
            False,
            id="unquoted_keys",
        ),
        pytest.param(
            "{'message': {'query_graph': {'nodes': {}, 'edges': {}}}}",
            "stop",
            None,
            False,
            id="single_quotes",
        ),
        pytest.param(
            "```yaml\nmessage:\n  query_graph:\n    nodes:\n      n0:\n        ids: [MONDO:0041052]\n```",
            "stop",
            None,
            False,
            id="yaml",
        ),
    ],
)
def test_read_reply(text, finish_reason, query, refused):
    assert read_reply(text, finish_reason) == (query, refused)
