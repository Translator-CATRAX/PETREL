import httpx
import pytest

from petrel_core.nodenorm import nodenorm_versions


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"version": "2.5.1", "biolink_model": {"tag": "v4.4.3"}}, "'babel_version'"),
        ({"version": "2.5.1", "babel_version": "x", "biolink_model": None}, "TypeError"),
        ([], "TypeError"),
    ],
)
def test_nodenorm_versions_with_a_bad_status(body, message):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    with pytest.raises(ValueError, match="Node Normalization status has no usable version fields") as raised:
        nodenorm_versions(client)
    assert message in str(raised.value)


def test_nodenorm_versions_with_a_failed_status_call():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    with pytest.raises(httpx.HTTPError, match="^Node Normalization status: Server error '503"):
        nodenorm_versions(client)
