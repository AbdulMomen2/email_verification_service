"""What to do with a result. Four answers on top of the detailed statuses."""

SEND = {
    "valid": "safe",
    "accept_all": "risky",
    "risky": "risky",
    "invalid": "dont_send",
    "not_found": "dont_send",
    "do_not_mail": "dont_send",
    "unknown": "unknown",
}
GROUPS = ("safe", "risky", "dont_send", "unknown")


def advice(status: str) -> str:
    return SEND.get(status, "unknown")


def grouped(counts: dict[str, int]) -> dict[str, int]:
    groups = dict.fromkeys(GROUPS, 0)
    for status, count in counts.items():
        groups[advice(status)] += count
    return groups
