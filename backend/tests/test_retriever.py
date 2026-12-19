import httpx
import pytest

from petrel.clients.retriever import is_retryable, read_reply

REQUEST = httpx.Request("POST", "https://retriever.example/query")


def status_error(code):
    response = httpx.Response(code, request=REQUEST)
    return httpx.HTTPStatusError(str(code), request=REQUEST, response=response)


@pytest.mark.parametrize(
    "error, expected",
    [
        pytest.param(status_error(302), True, id="redirect"),
        pytest.param(status_error(400), False, id="400"),
        pytest.param(status_error(401), True, id="401"),
        pytest.param(status_error(403), True, id="403"),
        pytest.param(status_error(404), True, id="404"),
        pytest.param(status_error(408), True, id="408"),
        pytest.param(status_error(413), False, id="413"),
        pytest.param(status_error(422), False, id="422"),
        pytest.param(status_error(424), True, id="424_backend_down"),
        pytest.param(status_error(429), True, id="429"),
        pytest.param(status_error(500), True, id="500"),
        pytest.param(status_error(503), True, id="503"),
        pytest.param(httpx.ConnectError("refused"), True, id="connect"),
        pytest.param(httpx.ReadTimeout("too slow"), True, id="timeout"),
        pytest.param(httpx.DecodingError("broken"), True, id="broken_reply"),
    ],
)
def test_is_retryable(error, expected):
    assert is_retryable(error) is expected


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"<html>Maintenance</html>", id="html"),
        pytest.param(b'{"status": "Success", "message": {', id="cut_off"),
        pytest.param(b"[]", id="list"),
        pytest.param(b'{"message": {"results": []}}', id="no_status"),
        pytest.param(b'{"status": null}', id="null_status"),
    ],
)
def test_read_reply_refuses_a_broken_reply(content):
    with pytest.raises(httpx.DecodingError, match="Retriever sent a broken reply"):
        read_reply(httpx.Response(200, content=content, request=REQUEST))


def test_read_reply():
    reply = {"status": "Failed", "message": {"results": []}}
    assert read_reply(httpx.Response(200, json=reply, request=REQUEST)) == reply
    with pytest.raises(httpx.HTTPStatusError, match="424"):
        read_reply(httpx.Response(424, json=reply, request=REQUEST))
