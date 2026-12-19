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
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500 or error.response.status_code == 429
    return isinstance(error, httpx.TransportError)


def post_query(query: dict[str, Any], client: httpx.Client) -> dict[str, Any]:
    # Dehydrated answers have no node and edge properties. The full answer to a two-hop query can pass 400 MB.
    for attempt in range(QUERY_TRIES):
        try:
            response = client.post(
                f"{RETRIEVER_URL}/query",
                json={**query, "parameters": {"tier": 0, "tier_fallback": False, "dehydrated": True}},
                timeout=QUERY_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            break
        except (httpx.HTTPStatusError, httpx.TransportError) as error:
            if not is_retryable(error) or attempt == QUERY_TRIES - 1:
                raise
            time.sleep(RETRY_WAIT_SECONDS[attempt])
    result: dict[str, Any] = response.json()
    return result
