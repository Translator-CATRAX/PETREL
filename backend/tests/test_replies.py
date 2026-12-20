import pytest

from petrel.core.replies import read_reply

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
        pytest.param(
            f'{{"message": {{"query_graph": {GRAPH}}}', "length", None, False, id="cut_off_inside_json"
        ),
        pytest.param("TRAPI is a format that", "length", None, False, id="cut_off_words"),
        pytest.param("", "stop", None, False, id="empty"),
        pytest.param('{"nodes": {}, "edges": {}}', "stop", None, False, id="json_without_query_graph"),
        pytest.param('{"message": {"query_graph": null}}', "stop", None, False, id="null_query_graph"),
        pytest.param(f'{{"message": {{"query_graph": {GRAPH}}}', "stop", None, False, id="missing_brace"),
        pytest.param('{"message": {"query_graph": {},}}', "stop", None, False, id="extra_comma"),
    ],
)
def test_read_reply(text, finish_reason, query, refused):
    assert read_reply(text, finish_reason) == (query, refused)
