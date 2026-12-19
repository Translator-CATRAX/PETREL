import json
from copy import deepcopy
from typing import Any

from reasoner_validator.validator import TRAPIResponseValidator

from ploverai.core.trapi import BIOLINK_VERSION, TRAPI_VERSION


def failure_codes(validator: TRAPIResponseValidator) -> list[str]:
    return list(json.loads(validator.dump_critical(flat=True))) + list(
        json.loads(validator.dump_errors(flat=True))
    )


def trapi_errors(query: dict[str, Any]) -> list[str]:
    validator = TRAPIResponseValidator(trapi_version=TRAPI_VERSION, biolink_version=BIOLINK_VERSION)
    validator.is_valid_trapi_query(query, "Query")
    if not failure_codes(validator):
        message = deepcopy(query["message"])
        for edge in message.get("query_graph", {}).get("edges", {}).values():
            # A TRAPI 1.x key. unknown_keys reports it, but the validator crashes when its shape is wrong.
            edge.pop("qualifier_constraints", None)
        validator.has_valid_query_graph(message)
    return sorted(failure_codes(validator))
