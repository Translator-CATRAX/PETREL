from typing import Any

import httpx

from petrel.clients.nodenorm import get_normalized_nodes
from petrel.core.checks import preferred_ids

NAMERES_URL = "https://name-resolution-sri.renci.org/lookup"
LOOKUP_LIMIT = 10
HUMAN = "NCBITaxon:9606"
HUMAN_CATEGORIES = {"biolink:Gene", "biolink:Protein"}


def lookup(name: str, client: httpx.Client, category: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, str | int | bool] = {"string": name, "limit": LOOKUP_LIMIT, "autocomplete": False}
    if category:
        params["biolink_type"] = category
        # Without this, a gene name lists the same gene in other species first
        if category in HUMAN_CATEGORIES:
            params["only_taxa"] = HUMAN
    response = client.get(NAMERES_URL, params=params)
    response.raise_for_status()
    hits: list[dict[str, Any]] = response.json()
    return hits


def find_ids(name: str, client: httpx.Client, category: str | None = None) -> list[str]:
    curies = [hit["curie"] for hit in lookup(name, client, category)]
    preferred = preferred_ids(get_normalized_nodes(curies, client))
    return list(dict.fromkeys(preferred[curie] or curie for curie in curies))
