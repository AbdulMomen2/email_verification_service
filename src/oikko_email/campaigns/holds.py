"""Plain-language meaning, owner and next action for every hold and blocker code.

Pure data: the store and UI use it so each hold says who acts and what to do next.
"""

from collections.abc import Mapping

# Decision reason codes that mean "the campaign profile holds this on purpose".
POLICY_HOLD_CODES = frozenset(
    {"PROFILE_FREE_EMAIL", "PROFILE_ROLE_ADDRESS", "BELOW_MINIMUM_SCORE", "DOMAIN_RISK_REVIEW"}
)

OUTREACH = "Outreach lead"
LIST_OWNER = "List owner"
SENDING_ADMIN = "ESP / domain admin"
ENGINEERING = "Engineering"
OPERATOR = "Campaign operator"

HOLDS: Mapping[str, tuple[str, str, str]] = {
    # Release eligibility (per recipient).
    "NOT_TARGET": ("Not a Target in the run", OUTREACH, "Leave out, or change the profile."),
    "ROUTING_REQUIRED_FOR_TARGET": (
        "Domain has no usable mail route",
        OPERATOR,
        "Run a DNS recheck; drop the row if the domain stays unroutable.",
    ),
    "MAILBOX_EVIDENCE_REQUIRED": (
        "No confirmed mailbox",
        OPERATOR,
        "Verify the address with an approved verifier and import the results.",
    ),
    "MAILBOX_EVIDENCE_EXPIRED": (
        "Mailbox evidence expired",
        OPERATOR,
        "Re-verify the address and import fresh dated results.",
    ),
    "MAILBOX_EVIDENCE_REVOKED": (
        "Mailbox evidence was removed",
        OPERATOR,
        "Re-import the evidence file, or verify the address again.",
    ),
    "MAILBOX_EVIDENCE_CHANGED": (
        "Newer evidence no longer confirms the mailbox",
        OPERATOR,
        "Leave out; the latest check did not accept the mailbox.",
    ),
    "SYNTHETIC_EVIDENCE": ("Test evidence only", ENGINEERING, "Never release; use real evidence."),
    "ADDRESS_UNAVAILABLE": ("Address is not valid", LIST_OWNER, "Fix the address in the list."),
    "ADDRESS_CHANGED_SINCE_RUN": (
        "Address edited after verification",
        OPERATOR,
        "Re-run verification so the new address gets its own evidence.",
    ),
    "CONTACT_DELETED": ("Contact deleted", LIST_OWNER, "Nothing to do; it will not be sent."),
    "RUN_DELETED": ("Source run deleted", OPERATOR, "Re-run verification and prepare a new wave."),
    "POLICY_VERSION_MISMATCH": (
        "Run used different campaign rules",
        OPERATOR,
        "Re-run verification with the campaign's profile.",
    ),
    "SUPPRESSED_EMAIL": ("Address is suppressed", OUTREACH, "Do not contact."),
    "SUPPRESSED_DOMAIN": ("Domain is suppressed", OUTREACH, "Do not contact."),
    "ALREADY_RELEASED": ("Already in a wave", OPERATOR, "Nothing to do."),
    "RECIPIENTS_CHANGED": (
        "Wave recipients changed",
        ENGINEERING,
        "Cancel the wave and prepare a new one.",
    ),
    "FILE_CHANGED_SINCE_APPROVAL": (
        "Contact details changed after approval",
        OPERATOR,
        "Prepare and approve a new wave.",
    ),
    # Campaign-level blockers.
    "CAMPAIGN_PAUSED": ("Campaign is paused", OUTREACH, "Resume the campaign when it is safe."),
    "CAMPAIGN_COMPLETED": ("Campaign is completed", OUTREACH, "Start a new campaign."),
    "SETUP_NOT_APPROVED": (
        "Setup is not approved",
        OUTREACH,
        "Finish the readiness checklist, then approve the setup.",
    ),
    "PRIOR_WAVE_UNRESOLVED": (
        "An earlier wave is not reconciled",
        OPERATOR,
        "Send or cancel it, import its outcomes and reconcile it.",
    ),
    "RUN_DEGRADED": (
        "Verification run had many DNS failures",
        OPERATOR,
        "Run a DNS recheck, or acknowledge the degraded run.",
    ),
    "WAVE_LIMIT_EXCEEDED": (
        "Wave is larger than allowed",
        OPERATOR,
        "Use at most the allowed wave size.",
    ),
    "STOP_RULE": (
        "Stop rule triggered",
        OUTREACH,
        "Review list quality and evidence before sending more.",
    ),
    # Run-level groups.
    "NEEDS_MAILBOX_EVIDENCE": (
        "Can become eligible with mailbox evidence",
        OPERATOR,
        "Verify these with an approved verifier and import the dated results.",
    ),
    "NEEDS_DNS_RECHECK": (
        "Temporary DNS failure",
        OPERATOR,
        "Run a DNS recheck by domain.",
    ),
    "HELD_BY_POLICY": (
        "Held by campaign policy",
        OUTREACH,
        "Keep held, or choose a different profile on purpose.",
    ),
}


def describe(code: str, count: int | None = None) -> dict:
    base, _, detail = code.partition(":")
    label, owner, action = HOLDS.get(
        code, HOLDS.get(base, (code.replace("_", " ").capitalize(), OPERATOR, "Review this row."))
    )
    if detail:
        label = f"{label}: {detail.replace('_', ' ').lower()}"
    item = {"code": code, "label": label, "owner": owner, "next_action": action}
    if count is not None:
        item["count"] = count
    return item
