"""One place for every tunable (spec section 14).

Defaults live in `defaults.toml` next to this module. An operator file named by
`OIKKO_CONFIG` is merged over them key by key, so a server only lists what it
changes. Values are read once and cached; tests call `reload()` after changing the
environment.
"""

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULTS = Path(__file__).with_name("defaults.toml")


def _merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@lru_cache(maxsize=1)
def config() -> dict[str, Any]:
    with DEFAULTS.open("rb") as handle:
        values = tomllib.load(handle)
    path = os.getenv("OIKKO_CONFIG", "").strip()
    if path:
        with Path(path).open("rb") as handle:
            values = _merge(values, tomllib.load(handle))
    return values


def reload() -> dict[str, Any]:
    config.cache_clear()
    return config()


def get(dotted: str, default: Any = None) -> Any:
    """`get("smtp.max_rcpt_per_session")` → the configured value."""
    node: Any = config()
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node
