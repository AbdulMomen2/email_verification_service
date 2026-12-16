"""Local exact email and domain suppression."""

import csv
import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from oikko_email.verification.address import Address, inspect_address


@dataclass(frozen=True)
class Suppression:
    emails: frozenset[str]
    domains: frozenset[str]
    # The list shared by every workspace, as a check on a lowercase address.
    shared: Callable[[str], bool] | None = None

    def match(self, address: Address) -> str | None:
        if address.normalized in self.emails:
            return "SUPPRESSED_EMAIL"
        if address.domain in self.domains:
            return "SUPPRESSED_DOMAIN"
        if self.shared and address.normalized and self.shared(address.normalized.lower()):
            return "SUPPRESSED_EMAIL"
        return None


def load_suppression(path: Path) -> Suppression:
    entries: dict[str, set[str]] = {"EMAIL": set(), "DOMAIN": set()}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if reader.fieldnames != ["scope", "value"]:
            raise ValueError("Suppression CSV must have scope,value headers")
        for row in reader:
            scope, value = row.get("scope"), row.get("value")
            if None in row or scope not in entries or not value:
                raise ValueError(f"Malformed suppression entry on line {reader.line_num}")
            if scope == "EMAIL":
                key = inspect_address(value).normalized
            else:
                domain = value.strip()
                key = (
                    inspect_address(f"suppression@{domain}").domain
                    if domain and "@" not in domain
                    else None
                )
            if key is None:
                raise ValueError(f"Invalid suppression value on line {reader.line_num}")
            entries[scope].add(key)
    return Suppression(frozenset(entries["EMAIL"]), frozenset(entries["DOMAIN"]))


def tenant_suppression(tenant: str) -> Suppression | None:
    """Read the tenant's current policy from an operator-managed directory."""
    directory = os.getenv("OIKKO_SUPPRESSION_DIR")
    if not directory:
        return None
    filename = hashlib.sha256(tenant.encode("utf-8")).hexdigest() + ".csv"
    return load_suppression(Path(directory) / filename)
