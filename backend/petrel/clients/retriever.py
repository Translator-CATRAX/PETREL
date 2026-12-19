import time
from typing import Any

import httpx

RETRIEVER_URL = "https://retriever.ci.transltr.io"
QUERY_TIMEOUT_SECONDS = 300
RETRY_WAIT_SECONDS = (2, 10)
QUERY_TRIES = len(RETRY_WAIT_SECONDS) + 1


def get_meta_kg(client: httpx.Client) -> dict[str, Any]:
    response = client.get(f"{RETRIEVER_URL}/meta_knowledge_graph")
    response.raise_for_status()
    meta_kg: dict[str, Any] = response.json()
    return meta_kg


def is_retryable(error: httpx.HTTPError) -> bool:
    if isinstance(error, httpx.HTTPStatusError) and error.response.is_client_error:
        # Retriever answers 424 when its own backend is down
        return error.response.status_code in (424, 429)
    return True


def read_json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def read_reply(response: httpx.Response) -> dict[str, Any]:
    response.raise_for_status()
    reply = read_json_object(response)
    if not isinstance(reply.get("status"), str):
        raise httpx.DecodingError("Retriever sent a broken reply", request=response.request)
    return reply


def post_query(query: dict[str, Any], client: httpx.Client) -> dict[str, Any]:
    # Dehydrated answers have no node and edge properties. The full answer to a two-hop query can pass 400 MB.
    for attempt in range(QUERY_TRIES):
        try:
            response = client.post(
                f"{RETRIEVER_URL}/query",
                json={**query, "parameters": {"tier": 0, "tier_fallback": False, "dehydrated": True}},
                timeout=QUERY_TIMEOUT_SECONDS,
            )
            reply = read_reply(response)
            break
        except httpx.HTTPError as error:
            if not is_retryable(error) or attempt == QUERY_TRIES - 1:
                raise
            time.sleep(RETRY_WAIT_SECONDS[attempt])
    return reply
