from typing import Any

import httpx

RETRIEVER_URL = "https://retriever.ci.transltr.io"
QUERY_TIMEOUT_SECONDS = 300


def get_meta_kg(client: httpx.Client) -> dict[str, Any]:
    response = client.get(f"{RETRIEVER_URL}/meta_knowledge_graph")
    response.raise_for_status()
    meta_kg: dict[str, Any] = response.json()
    return meta_kg


def post_query(query: dict[str, Any], client: httpx.Client) -> dict[str, Any]:
    # Dehydrated answers have no node and edge properties. The full answer to a two-hop query can pass 400 MB.
    response = client.post(
        f"{RETRIEVER_URL}/query",
        json={**query, "parameters": {"tier": 0, "tier_fallback": False, "dehydrated": True}},
        timeout=QUERY_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    result: dict[str, Any] = response.json()
    return result
