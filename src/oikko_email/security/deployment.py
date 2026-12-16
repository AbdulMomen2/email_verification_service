"""Deployment-level transport and tenancy policy shared by API and workers."""

import json
import os
import re
from dataclasses import dataclass, field

from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

REGION = re.compile(r"[a-z0-9][a-z0-9-]{0,47}\Z")
REGION_BINDING = """
CREATE TABLE IF NOT EXISTS oikko_deployment_region (
    singleton boolean PRIMARY KEY CHECK (singleton),
    region text NOT NULL
)
"""


@dataclass(frozen=True)
class DeploymentPolicy:
    require_https: bool = False
    require_db_tls: bool = False
    region: str | None = None
    tenant_regions: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if self.region is not None and not REGION.fullmatch(self.region):
            raise ValueError("Invalid deployment region")
        if self.tenant_regions and self.region is None:
            raise ValueError("Tenant region assignments require a deployment region")
        for key, region in self.tenant_regions.items():
            if not key or not isinstance(region, str) or not REGION.fullmatch(region):
                raise ValueError("Invalid tenant region assignment")

    @classmethod
    def from_environment(cls):
        def enabled(name: str) -> bool:
            value = os.getenv(name, "false").lower()
            if value not in {"true", "false"}:
                raise ValueError(f"{name} must be true or false")
            return value == "true"

        regions = json.loads(os.getenv("OIKKO_TENANT_REGIONS", "{}"))
        if not isinstance(regions, dict):
            raise ValueError("Tenant region assignments must be a JSON object")
        return cls(
            enabled("OIKKO_REQUIRE_HTTPS"),
            enabled("OIKKO_REQUIRE_DB_TLS"),
            os.getenv("OIKKO_DEPLOYMENT_REGION"),
            regions,
        )

    def allows_tenant(self, tenant: str) -> bool:
        return self.region is None or self.tenant_regions.get(tenant) == self.region

    def database_options(self, dsn: str) -> dict[str, str]:
        if not self.require_db_tls:
            return {}
        try:
            options = conninfo_to_dict(dsn)
        except ProgrammingError:
            raise ValueError("Invalid TLS database configuration") from None
        host = options.get("host", "")
        root = options.get("sslrootcert")
        if (
            not host
            or any(not address or address.startswith(("/", "@")) for address in host.split(","))
            or not root
        ):
            raise ValueError("Verified database TLS requires explicit TCP hosts and a trusted CA")
        # Disallow GSS encryption taking precedence over TLS. libpq authenticates the host.
        return {
            "sslmode": "verify-full",
            "ssl_min_protocol_version": "TLSv1.2",
            "gssencmode": "disable",
            "sslrootcert": root,
        }
