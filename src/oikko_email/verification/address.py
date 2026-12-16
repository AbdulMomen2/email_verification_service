"""Local syntax and normalization evidence."""

from dataclasses import dataclass

from email_validator import EmailNotValidError, validate_email


@dataclass(frozen=True)
class Address:
    normalized: str | None
    domain: str | None
    reason: str
    requires_smtputf8: bool = False


def inspect_address(raw: str, *, allow_quoted: bool = True) -> Address:
    """Parse an address. The verifier passes `allow_quoted=False` (spec CHK-1)."""
    if any(character in raw for character in ("\r", "\n", "\0")):
        return Address(None, None, "INVALID_SYNTAX")
    value = raw.strip()
    if not value:
        return Address(None, None, "EMAIL_MISSING")
    try:
        parsed = validate_email(
            value,
            check_deliverability=False,
            allow_display_name=True,
            allow_quoted_local=allow_quoted,
            allow_domain_literal=True,
            allow_smtputf8=True,
        )
    except EmailNotValidError:
        return Address(None, None, "INVALID_SYNTAX")
    if len(parsed.local_part.encode("utf-8")) > 64:
        return Address(None, None, "INVALID_SYNTAX")
    if getattr(parsed, "domain_address", None) is not None:
        return Address(parsed.normalized, None, "DOMAIN_LITERAL_UNSUPPORTED", parsed.smtputf8)
    normalized = f"{parsed.local_part}@{parsed.ascii_domain}"
    if len(normalized.encode("utf-8")) > 254:
        return Address(None, None, "INVALID_SYNTAX")
    return Address(
        normalized,
        parsed.ascii_domain,
        "SYNTAX_OK",
        parsed.smtputf8,
    )
