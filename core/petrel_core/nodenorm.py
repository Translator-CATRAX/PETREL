from typing import Any

import httpx

NODENORM_URL = "https://nodenormalization-sri.renci.org/get_normalized_nodes"
NODENORM_STATUS_URL = "https://nodenormalization-sri.renci.org/status"


def get_normalized_nodes(curies: list[str], client: httpx.Client) -> dict[str, Any]:
    # The service answers an empty list with HTTP 422
    if not curies:
        return {}
    response = client.post(
        NODENORM_URL, json={"curies": curies, "conflate": True, "drug_chemical_conflate": True}
    )
    response.raise_for_status()
    result: dict[str, Any] = response.json()
    return result


def nodenorm_versions(client: httpx.Client) -> dict[str, str]:
    try:
        response = client.get(NODENORM_STATUS_URL)
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise httpx.HTTPError(f"Node Normalization status: {error}") from error
    try:
        status = response.json()
        return {
            "nodenorm": status["version"],
            "babel": status["babel_version"],
            "biolink": status["biolink_model"]["tag"],
        }
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(f"Node Normalization status has no usable version fields: {error!r}") from error


def preferred_ids(response: dict[str, Any]) -> dict[str, str | None]:
    return {curie: entry["id"]["identifier"] if entry else None for curie, entry in response.items()}
