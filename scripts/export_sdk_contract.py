"""Export the versioned public jobs contract without connecting to a database."""

import json
import sys

from fastapi.openapi.utils import get_openapi

from oikko_email.api.app import create_app
from oikko_email.api.jobs import create_jobs_router
from oikko_email.jobs.store import JobStore

app = create_app()
contract = get_openapi(
    title=app.title,
    version=app.version,
    routes=create_jobs_router(JobStore(""), {"0" * 64: "fixture"}).routes,
)


# The nullable response fields map to more client languages in OpenAPI 3.0.
# Pydantic emits null unions in 3.1. Translate this one construct at SDK export.
def compatible_schema(node):
    if isinstance(node, dict):
        for value in list(node.values()):
            compatible_schema(value)
        variants = node.get("anyOf", [])
        if len(variants) == 2 and {"type": "null"} in variants:
            resolved = next(item for item in variants if item != {"type": "null"})
            node.pop("anyOf")
            if "$ref" in resolved:
                node["allOf"] = [resolved]
            else:
                node.update(resolved)
            node["nullable"] = True
        exclusive = node.get("exclusiveMaximum")
        if isinstance(exclusive, (int, float)) and not isinstance(exclusive, bool):
            node["maximum"] = exclusive
            node["exclusiveMaximum"] = True
    elif isinstance(node, list):
        for item in node:
            compatible_schema(item)


compatible_schema(contract)
contract["openapi"] = "3.0.3"
json.dump(contract, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
print()
