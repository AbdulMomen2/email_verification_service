"""Offline provider-domain classification and explicit typo suggestions."""

import json
import os
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType

from oikko_email.verification.address import Address, inspect_address

RELAY_DOMAINS = frozenset(
    {
        "privaterelay.appleid.com",
        "private.icloud.com",
        "mozmail.com",
        "simplelogin.com",
        "simplelogin.co",
        "aleeas.com",
    }
)
FREE_DOMAINS = frozenset({"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com"})
TYPO_DOMAINS = MappingProxyType(
    {
        "gamil.com": "gmail.com",
        "gmial.com": "gmail.com",
        "gmaill.com": "gmail.com",
        "gmail.con": "gmail.com",
        "hotmial.com": "hotmail.com",
        "hotmai.com": "hotmail.com",
        "hotmal.com": "hotmail.com",
        "outlok.com": "outlook.com",
        "outloook.com": "outlook.com",
        "yaho.com": "yahoo.com",
        "yahooo.com": "yahoo.com",
        "icoud.com": "icloud.com",
    }
)
KINDS = {"DISPOSABLE", "PRIVACY_RELAY", "FREE_PROVIDER", "UNLISTED"}


@dataclass(frozen=True)
class DomainSignal:
    category: str = "UNLISTED"
    did_you_mean: str | None = None
    dataset_version: str | None = None


@cache
def domain_data():
    package = files("oikko_email.verification").joinpath("data")
    version = package.joinpath("disposable-revision.txt").read_text(encoding="utf-8").strip()
    domains = package.joinpath("disposable.txt").read_text(encoding="utf-8")
    disposable = frozenset(
        line.strip().lower()
        for line in domains.splitlines()
        if line.strip() and not line.startswith(("#", "//"))
    )
    return disposable, version


@cache
def load_overrides(path: str) -> tuple[str, MappingProxyType]:
    limit = 1024 * 1024
    with Path(path).open(encoding="utf-8") as source:
        text = source.read(limit + 1)
    if len(text) > limit:
        raise ValueError("Domain overrides exceed the 1 Mi-character limit")
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("Domain overrides require a version and domains object")
    version = payload.get("version")
    domains = payload.get("domains")
    if not isinstance(version, str) or not version.strip() or not isinstance(domains, dict):
        raise ValueError("Domain overrides require a version and domains object")
    overrides = {}
    for number, (domain, category) in enumerate(domains.items(), start=1):
        parsed = inspect_address(f"check@{domain}") if isinstance(domain, str) else None
        if (
            not parsed
            or not parsed.domain
            or not isinstance(category, str)
            or category not in KINDS
            or parsed.domain in overrides
        ):
            raise ValueError(f"Invalid or duplicate domain override at entry {number}")
        overrides[parsed.domain] = category
    return version, MappingProxyType(overrides)


def assess_domain(address: Address, override_path: str | None = None) -> DomainSignal:
    if not address.domain or not address.normalized:
        return DomainSignal()
    domain = address.domain
    disposable, version = domain_data()
    suffixes = [domain]
    while suffixes[-1].count(".") > 1:
        suffixes.append(suffixes[-1].split(".", 1)[1])
    override_path = override_path or os.getenv("OIKKO_DOMAIN_OVERRIDES")
    if override_path:
        override_version, overrides = load_overrides(override_path)
        if domain in overrides:
            return DomainSignal(overrides[domain], dataset_version=f"override:{override_version}")
    if any(suffix in RELAY_DOMAINS for suffix in suffixes):
        return DomainSignal("PRIVACY_RELAY", dataset_version="relay-v1")
    if domain in FREE_DOMAINS:
        return DomainSignal("FREE_PROVIDER", dataset_version="free-v1")
    if domain in TYPO_DOMAINS:
        local = address.normalized.rsplit("@", 1)[0]
        return DomainSignal(
            did_you_mean=f"{local}@{TYPO_DOMAINS[domain]}", dataset_version="typo-v1"
        )
    if any(suffix in disposable for suffix in suffixes):
        return DomainSignal("DISPOSABLE", dataset_version=version)
    return DomainSignal(dataset_version=version)
