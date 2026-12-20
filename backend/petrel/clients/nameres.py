import httpx

from petrel.clients.nodenorm import get_normalized_nodes
from petrel.core.checks import preferred_ids

NAMERES_URL = "https://name-resolution-sri.renci.org/lookup"
LOOKUP_LIMIT = 10


def find_ids(name: str, client: httpx.Client) -> list[str]:
    response = client.get(NAMERES_URL, params={"string": name, "limit": LOOKUP_LIMIT, "autocomplete": False})
    response.raise_for_status()
    curies = [match["curie"] for match in response.json()]
    preferred = preferred_ids(get_normalized_nodes(curies, client))
    return list(dict.fromkeys(preferred[curie] or curie for curie in curies))
