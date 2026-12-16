"""Provider-independent mailbox evidence contract."""

import re
from collections.abc import Callable
from enum import StrEnum


class MailboxEvidence(StrEnum):
    """ACCEPTED requires address-level evidence and a non-catch-all determination."""

    ACCEPTED = "MAILBOX_ACCEPTED"
    ACCEPTED_UNCONFIRMED = "MAILBOX_ACCEPTED_UNCONFIRMED"
    NOT_FOUND = "MAILBOX_NOT_FOUND"
    CATCH_ALL = "ACCEPT_ALL_CONFIRMED"
    INCONCLUSIVE = "MAILBOX_INCONCLUSIVE"
    POLICY_BLOCKED = "MAILBOX_POLICY_BLOCKED"
    GREYLISTED = "MAILBOX_GREYLISTED"
    QUOTA = "MAILBOX_QUOTA_EXCEEDED"
    TEMPORARY_FAILURE = "MAILBOX_TEMPORARY_FAILURE"
    SMTPUTF8_UNSUPPORTED = "SMTPUTF8_UNSUPPORTED"
    UNCHECKED = "MAILBOX_UNCHECKED"
    # Live-probe refinements (spec 5.3). The legacy `classify_reply` never returns these.
    DISABLED = "MAILBOX_DISABLED"  # 5.2.1: the account exists but is disabled
    RATE_LIMITED = "PROBE_RATE_LIMITED"  # 421 4.7.28, 450 4.2.1: slow down
    INFRA_ERROR = "PROBE_INFRA_ERROR"  # 5.7.25: our IP has no PTR
    CANNOT_VERIFY = "MAILBOX_CANNOT_VERIFY"  # 252: the server will not say
    TIMEOUT = "PROBE_TIMEOUT"  # timeout, refused or dropped connection


MailboxLookup = Callable[[str], MailboxEvidence]


RETRYABLE_MAILBOX = frozenset(
    {
        MailboxEvidence.GREYLISTED,
        MailboxEvidence.QUOTA,
        MailboxEvidence.TEMPORARY_FAILURE,
    }
)


def classify_reply(code: int, reply: bytes) -> MailboxEvidence:
    """Interpret a recipient-stage reply. Missing enhanced codes remain ambiguous."""
    message = reply[:1024]
    status = re.match(rb"([245]\.\d{1,3}\.\d{1,3})(?:\s|$)", message)
    enhanced = status.group(1) if status else b""
    if enhanced and enhanced[0:1] != str(code // 100).encode("ascii"):
        return MailboxEvidence.INCONCLUSIVE
    if code in {250, 251}:
        return MailboxEvidence.ACCEPTED_UNCONFIRMED
    if 400 <= code < 600 and enhanced in {b"4.2.2", b"5.2.2"}:
        return MailboxEvidence.QUOTA
    if 400 <= code < 500:
        greylist = rb"\bgr[ae]y[ -]?list(?:ed|ing)?\b"
        negated = rb"\b(?:not|no|never)\s+" + greylist
        if re.search(greylist, message, re.I) and not re.search(negated, message, re.I):
            return MailboxEvidence.GREYLISTED
        return MailboxEvidence.TEMPORARY_FAILURE
    if 500 <= code < 600 and enhanced.startswith(b"5.7."):
        return MailboxEvidence.POLICY_BLOCKED
    if code == 550 and enhanced == b"5.1.1":
        return MailboxEvidence.NOT_FOUND
    return MailboxEvidence.INCONCLUSIVE


# Live servers often omit the enhanced code or use 5.1.x variants. These phrases come
# from Postfix, Exim, Exchange/Microsoft 365, Google and common gateways.
USER_UNKNOWN = re.compile(
    rb"user unknown|unknown user|no such user|no such recipient|does not exist|"
    rb"doesn't exist|recipient not found|recipientnotfound|mailbox not found|"
    rb"no mailbox|invalid recipient|unknown recipient|address unknown|"
    rb"mailbox unavailable|not a valid mailbox|unrouteable address|undeliverable address",
    re.I,
)
POLICY = re.compile(
    rb"spam|block|blacklist|blocklist|denylist|spamhaus|reputation|banned|"
    rb"not allowed|relay|rbl|dnsbl|policy|abuse|too many",
    re.I,
)
QUOTA_TEXT = re.compile(
    rb"quota|mailbox (?:is )?full|over ?quota|insufficient (?:system )?storage", re.I
)
DISABLED_TEXT = re.compile(rb"disabled|inactive|suspended", re.I)
RATE_LIMIT_TEXT = re.compile(
    rb"rate limit|too many (?:connections|messages|recipients)|try again later", re.I
)
ENHANCED = re.compile(rb"([245])\.(\d{1,3})\.(\d{1,3})(?:\s|$)")
NOT_FOUND_CODES = {b"5.1.0", b"5.1.1", b"5.1.10", b"5.1.6", b"5.5.1"}


def enhanced_code(reply: bytes | str) -> str | None:
    """The RFC 3463 enhanced status code at the start of a reply, if any."""
    if isinstance(reply, str):
        reply = reply.encode("utf-8", "replace")
    match = ENHANCED.match(reply.lstrip()[:32])
    return match.group(0).strip().decode("ascii") if match else None


def classify_rcpt(code: int, reply: bytes) -> MailboxEvidence:
    """Classify a live RCPT reply (spec 5.3): enhanced code first, then wording.

    Only a permanent answer about the mailbox is NOT_FOUND or DISABLED. Every 4xx,
    timeout and policy reply stays UNKNOWN-class (R2), and policy wording always wins
    over user-unknown wording.
    """
    message = reply[:1024]
    enhanced = (enhanced_code(message) or "").encode("ascii")
    klass = str(code // 100).encode("ascii")
    if enhanced and enhanced[:1] != klass:
        return MailboxEvidence.INCONCLUSIVE
    if code in {250, 251}:
        return MailboxEvidence.ACCEPTED_UNCONFIRMED
    if code == 252:
        return MailboxEvidence.CANNOT_VERIFY
    if enhanced == b"5.7.25":
        return MailboxEvidence.INFRA_ERROR
    if enhanced in {b"4.2.2", b"5.2.2"} or (code in {452, 552} and QUOTA_TEXT.search(message)):
        return MailboxEvidence.QUOTA
    if code in {452, 552} and not enhanced:
        return MailboxEvidence.QUOTA
    if 400 <= code < 500:
        if enhanced in {b"4.7.28", b"4.2.1"} or (
            code == 421 and RATE_LIMIT_TEXT.search(message) and enhanced != b"4.7.0"
        ):
            return MailboxEvidence.RATE_LIMITED
        greylist = rb"\bgr[ae]y[ -]?list(?:ed|ing)?\b"
        negated = rb"\b(?:not|no|never)\s+" + greylist
        if re.search(greylist, message, re.I) and not re.search(negated, message, re.I):
            return MailboxEvidence.GREYLISTED
        if enhanced.startswith(b"4.7.") or (code == 421 and POLICY.search(message)):
            return MailboxEvidence.POLICY_BLOCKED
        return MailboxEvidence.TEMPORARY_FAILURE
    if not 500 <= code < 600:
        return MailboxEvidence.INCONCLUSIVE
    if enhanced.startswith(b"5.7.") or POLICY.search(message):
        return MailboxEvidence.POLICY_BLOCKED
    if enhanced == b"5.2.1" or (enhanced.startswith(b"5.2.") and DISABLED_TEXT.search(message)):
        return MailboxEvidence.DISABLED
    microsoft_unknown = enhanced == b"5.4.1" and re.search(
        rb"access denied|rejected", message, re.I
    )
    if enhanced in NOT_FOUND_CODES or microsoft_unknown or USER_UNKNOWN.search(message):
        return MailboxEvidence.NOT_FOUND
    return MailboxEvidence.INCONCLUSIVE
