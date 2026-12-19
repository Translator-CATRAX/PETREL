from typing import Any

import httpx

NODENORM_URL = "https://nodenormalization-sri.renci.org/get_normalized_nodes"


def get_normalized_nodes(curies: list[str], client: httpx.Client) -> dict[str, Any]:
    response = client.post(
        NODENORM_URL, json={"curies": curies, "conflate": True, "drug_chemical_conflate": True}
    )
    response.raise_for_status()
    result: dict[str, Any] = response.json()
    return result
