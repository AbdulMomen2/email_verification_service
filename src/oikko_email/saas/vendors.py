"""Map verification-vendor CSV results to typed mailbox evidence.

Mappings are versioned. Unknown statuses reject the whole file with a line
number; nothing defaults to an accepted mailbox.
"""

import csv
from collections.abc import Iterator
from dataclasses import dataclass, field
from io import StringIO

from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence

MAPPING_VERSION = "vendor-map-v1"
SOURCES = ("bouncer", "zerobounce", "generic")
MAX_EVIDENCE_ROWS = 250_000

_EMAIL = ("email", "email_address", "address", "e_mail")
_STATUS = ("status", "result", "zb_status")
_REASON = ("reason", "sub_status", "substatus", "zb_sub_status", "zb_substatus")
_ACCEPT_ALL = ("accept_all", "acceptall", "catch_all", "catchall")
_FLAGS = {
    "disposable": ("disposable",),
    "role": ("role", "role_based"),
    "free": ("free", "free_email"),
}
TRUE = frozenset({"true", "yes", "1", "y"})


class EvidenceFileError(ValueError):
    """The uploaded result file cannot be mapped safely."""


@dataclass(frozen=True)
class VendorResult:
    line: int
    normalized_email: str
    mailbox: MailboxEvidence
    vendor_status: str
    vendor_reason: str
    flags: dict[str, bool] = field(default_factory=dict)
    strong_risk: bool = False


def _key(name: str) -> str:
    return "_".join(name.strip().lower().replace("-", " ").split())


def _pick(header: dict[str, str], names: tuple[str, ...]) -> str | None:
    return next((header[name] for name in names if name in header), None)


def _bouncer(status: str, reason: str, accept_all: bool) -> tuple[MailboxEvidence, bool]:
    if status == "deliverable":
        return (MailboxEvidence.CATCH_ALL if accept_all else MailboxEvidence.ACCEPTED), False
    if status == "risky":
        if accept_all or reason in {"accept_all", "accept-all"}:
            return MailboxEvidence.CATCH_ALL, False
        return MailboxEvidence.INCONCLUSIVE, False
    if status == "undeliverable":
        if reason in {"rejected_email", "invalid_email", "invalid_domain", "unavailable_mailbox"}:
            return MailboxEvidence.NOT_FOUND, False
        if reason in {"rejected_by_policy", "blocked"}:
            return MailboxEvidence.POLICY_BLOCKED, False
        return MailboxEvidence.INCONCLUSIVE, False
    if status == "unknown":
        return MailboxEvidence.TEMPORARY_FAILURE, False
    raise KeyError(status)


def _zerobounce(status: str, reason: str, accept_all: bool) -> tuple[MailboxEvidence, bool]:
    if status == "valid":
        return MailboxEvidence.ACCEPTED, False
    if status in {"catch-all", "catch_all", "catchall"}:
        return MailboxEvidence.CATCH_ALL, False
    if status == "invalid":
        if reason in {"mailbox_not_found", "does_not_accept_mail", "no_dns_entries"}:
            return MailboxEvidence.NOT_FOUND, False
        return MailboxEvidence.INCONCLUSIVE, False
    if status in {"spamtrap", "abuse", "do_not_mail"}:
        return MailboxEvidence.INCONCLUSIVE, True
    if status == "unknown":
        return MailboxEvidence.TEMPORARY_FAILURE, False
    raise KeyError(status)


_GENERIC = {
    "accepted": MailboxEvidence.ACCEPTED,
    "not_found": MailboxEvidence.NOT_FOUND,
    "catch_all": MailboxEvidence.CATCH_ALL,
    "inconclusive": MailboxEvidence.INCONCLUSIVE,
    "policy_blocked": MailboxEvidence.POLICY_BLOCKED,
    "temporary_failure": MailboxEvidence.TEMPORARY_FAILURE,
    "unknown": MailboxEvidence.TEMPORARY_FAILURE,
}


def _generic(status: str, reason: str, accept_all: bool) -> tuple[MailboxEvidence, bool]:
    return _GENERIC[status], False


MAPPERS = {"bouncer": _bouncer, "zerobounce": _zerobounce, "generic": _generic}


def parse_vendor_csv(source: str, text: str) -> Iterator[VendorResult]:
    """Yield mapped rows. Raise EvidenceFileError for unknown headers or statuses."""
    if source not in MAPPERS:
        raise EvidenceFileError("Choose bouncer, zerobounce, or generic")
    mapper = MAPPERS[source]
    reader = csv.reader(StringIO(text.lstrip("﻿")), strict=True)
    try:
        names = next(reader)
    except (StopIteration, csv.Error):
        raise EvidenceFileError("The file is empty or is not a CSV") from None
    header = {_key(name): index for index, name in enumerate(names)}
    header_index = {name: str(index) for name, index in header.items()}
    email_at, status_at = _pick(header_index, _EMAIL), _pick(header_index, _STATUS)
    if email_at is None or status_at is None:
        raise EvidenceFileError("The file needs an email column and a status column")
    reason_at = _pick(header_index, _REASON)
    accept_at = _pick(header_index, _ACCEPT_ALL)
    flag_at = {flag: _pick(header_index, names) for flag, names in _FLAGS.items()}

    def cell(values: list[str], at: str | None) -> str:
        return values[int(at)].strip() if at is not None and int(at) < len(values) else ""

    try:
        for line, values in enumerate(reader, start=2):
            if line > MAX_EVIDENCE_ROWS + 1:
                raise EvidenceFileError("The file exceeds 250,000 rows")
            if not any(value.strip() for value in values):
                continue
            address = inspect_address(cell(values, email_at))
            status = cell(values, status_at).lower()
            reason = cell(values, reason_at).lower()
            accept_all = cell(values, accept_at).lower() in TRUE
            try:
                mailbox, strong = mapper(status, reason, accept_all)
            except KeyError:
                raise EvidenceFileError(
                    f"Line {line}: unknown {source} status. Nothing was imported."
                ) from None
            if address.normalized is None:
                continue
            flags = {
                flag: cell(values, at).lower() in TRUE
                for flag, at in flag_at.items()
                if at is not None
            }
            if accept_all:
                flags["accept_all"] = True
            yield VendorResult(line, address.normalized, mailbox, status, reason, flags, strong)
    except csv.Error as error:
        raise EvidenceFileError(f"Malformed CSV near line {reader.line_num}") from error
