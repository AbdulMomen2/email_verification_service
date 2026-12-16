"""Product feature flags read from the environment."""

import os


def campaigns_enabled() -> bool:
    """The campaign add-on is off unless OIKKO_FEATURE_CAMPAIGNS is truthy."""
    return os.getenv("OIKKO_FEATURE_CAMPAIGNS", "").strip().lower() in {"1", "true", "yes", "on"}
