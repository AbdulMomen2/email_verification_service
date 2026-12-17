// Formatting and plain-language explanations shared by every page.

export const number = value => (value ?? 0).toLocaleString();

// "About 5 to 8 minutes", from an estimate in minutes.
export function duration({ minutes_from: from, minutes_to: to }) {
  if (to <= 1) return "Under a minute";
  const [size, unit] = to < 90 ? [1, "minute"] : to < 48 * 60 ? [60, "hour"] : [1440, "day"];
  const low = Math.max(1, Math.floor(from / size));
  const high = Math.max(1, Math.ceil(to / size));
  return `About ${low === high ? number(high) : `${number(low)} to ${number(high)}`} ${unit}${high === 1 ? "" : "s"}`;
}

// Few enough that the next list may not finish.
export const creditLevel = left => (left <= 0 ? "empty" : left < 20 ? "low" : "ok");

export function percent(part, whole, digits = 1) {
  if (!whole) return "—";
  return `${((part / whole) * 100).toFixed(digits)}%`;
}

export function rate(value, digits = 2) {
  return value === null || value === undefined ? "—" : `${(value * 100).toFixed(digits)}%`;
}

export function date(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString(undefined, {
    month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit",
  });
}

export function ago(value, now = Date.now()) {
  if (!value) return "never";
  const seconds = Math.round((now - new Date(value).getTime()) / 1000);
  if (seconds < 45) return "just now";
  const units = [["year", 31536000], ["month", 2592000], ["day", 86400], ["hour", 3600], ["minute", 60]];
  for (const [unit, size] of units) {
    const amount = Math.floor(Math.abs(seconds) / size);
    if (amount >= 1) {
      const label = `${amount} ${unit}${amount === 1 ? "" : "s"}`;
      return seconds >= 0 ? `${label} ago` : `in ${label}`;
    }
  }
  return "just now";
}

export const DECISIONS = {
  TARGET: { label: "Target", tone: "green", help: "Eligible to send under the campaign profile." },
  REVIEW: { label: "Review", tone: "amber", help: "Held until evidence or a decision resolves it." },
  REJECT: { label: "Excluded", tone: "red", help: "Must not be sent." },
  UNVERIFIED: { label: "Not verified", tone: "slate", help: "No verification run includes this row yet." },
};

export const RUN_STATES = {
  QUEUED: { label: "Queued", tone: "slate" },
  PROCESSING: { label: "Running", tone: "blue" },
  COMPLETED: { label: "Completed", tone: "green" },
  FAILED: { label: "Failed", tone: "red" },
};

export const RELEASE_STATES = {
  READY: { label: "Prepared", tone: "blue" },
  APPROVED: { label: "Approved", tone: "violet" },
  SENT: { label: "Sent · awaiting reconcile", tone: "amber" },
  RECONCILED: { label: "Reconciled", tone: "green" },
  STALE: { label: "No longer current", tone: "red" },
  CANCELLED: { label: "Cancelled", tone: "slate" },
};

export const CAMPAIGN_STATES = {
  DRAFT: { label: "Draft", tone: "slate" },
  ACTIVE: { label: "Active", tone: "green" },
  PAUSED: { label: "Paused", tone: "amber" },
  COMPLETED: { label: "Completed", tone: "blue" },
};

// Plain-language reason codes. Unknown codes fall back to a readable form of the code.
export const REASONS = {
  SYNTAX_OK: "Address format is valid",
  INVALID_SYNTAX: "Address format is invalid",
  EMAIL_MISSING: "No email in this row",
  DOMAIN_LITERAL_UNSUPPORTED: "IP-address domains are not supported",
  SUPPRESSED_EMAIL: "Address is blocked",
  SUPPRESSED_DOMAIN: "Domain is blocked",
  MX_PRESENT: "Domain accepts mail (MX found)",
  IMPLICIT_MX: "Domain accepts mail (no MX, uses A record)",
  DOMAIN_NOT_FOUND: "Domain does not exist",
  NULL_MX: "Domain refuses all mail",
  NO_MAIL_SERVER: "Domain has no mail server",
  MALFORMED_MX: "Domain mail records are broken",
  MX_NO_ADDRESS: "Mail server has no address",
  DNS_DESTINATION_BLOCKED: "Mail server points to a private network",
  DNS_TIMEOUT: "DNS lookup timed out — re-run to retry",
  DNS_TEMPORARY_FAILURE: "DNS lookup failed temporarily — re-run to retry",
  DNS_BUDGET_EXHAUSTED: "DNS lookup was skipped — re-run to retry",
  MAILBOX_UNCHECKED: "Mailbox not checked yet",
  MAILBOX_EVIDENCE_REQUIRED: "Needs a mailbox check (import verifier results)",
  MAILBOX_ACCEPTED: "Mailbox confirmed",
  MAILBOX_ACCEPTED_UNCONFIRMED: "Server accepted, mailbox not confirmed",
  MAILBOX_NOT_FOUND: "Mailbox does not exist",
  ACCEPT_ALL_CONFIRMED: "Catch-all domain (accepts any address)",
  MAILBOX_INCONCLUSIVE: "Mailbox check was inconclusive",
  MAILBOX_POLICY_BLOCKED: "Mail server refused the check",
  MAILBOX_GREYLISTED: "Greylisted — retry later",
  MAILBOX_QUOTA_EXCEEDED: "Mailbox is full",
  MAILBOX_TEMPORARY_FAILURE: "Verifier could not decide (unknown)",
  SMTPUTF8_REQUIRED: "Needs international email support",
  SMTPUTF8_UNSUPPORTED: "Server cannot receive international addresses",
  DISPOSABLE_DOMAIN: "Disposable email domain",
  SYSTEM_ROLE_ADDRESS: "System address (noreply, postmaster…)",
  DOMAIN_TYPO_SUGGESTION: "Looks like a domain typo",
  PRIVACY_RELAY_DOMAIN: "Private relay address",
  DOMAIN_RISK_REVIEW: "Domain has a risk signal",
  PROFILE_FREE_EMAIL: "Free provider not allowed by this profile",
  PROFILE_ROLE_ADDRESS: "Role inbox not allowed by this profile",
  BELOW_MINIMUM_SCORE: "Fit score below the profile minimum",
  ROUTING_REQUIRED_FOR_TARGET: "Domain routing must be confirmed",
  NOT_TARGET: "Not a Target in this run",
  MAILBOX_EVIDENCE_EXPIRED: "Mailbox evidence expired",
  SYNTHETIC_EVIDENCE: "Test-fixture evidence",
  ADDRESS_UNAVAILABLE: "Address unavailable",
  CONTACT_DELETED: "Contact was deleted from the list",
  ALREADY_RELEASED: "Already in an earlier wave",
  SPAM_TRAP_FEED_MATCH: "Matched a spam-trap feed",
  TOXIC_DOMAIN_FEED_MATCH: "Matched a toxic-domain feed",
  PARKED_DOMAIN_OBSERVED: "Domain looks parked",
  PROTECTED_DOMAIN_LOOKALIKE: "Looks like a protected brand domain",
  HARD_BOUNCE_ABOVE_2_PERCENT: "Hard bounces above 2%",
  COMPLAINTS_ABOVE_0_3_PERCENT: "Spam complaints above 0.3%",
  EVIDENCE_IMPORTED_AFTER_RUN: "Evidence was imported after this run",
  CONTACTS_CHANGED_AFTER_RUN: "Contacts changed after this run",
};

export function reason(code) {
  if (!code) return "";
  return REASONS[code] || code.toLowerCase().replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
}

// The most useful single explanation for a row: the last specific reason wins.
export function primaryReason(codes = []) {
  const skip = new Set(["SYNTAX_OK", "MX_PRESENT", "IMPLICIT_MX", "MAILBOX_UNCHECKED"]);
  const specific = codes.filter(code => !skip.has(code));
  return specific.at(-1) || codes.at(-1) || "";
}

export const ACTIONS = {
  SEND: "Ready to send",
  REVIEW: "Review",
  RETRY_LATER: "Retry later",
  DO_NOT_SEND: "Do not send",
};

export const EMAIL_TYPES = {
  GENERIC_ROLE: "Role inbox (info@)",
  DEPARTMENT_ROLE: "Department (sales@)",
  EXECUTIVE_ROLE: "Executive (owner@)",
  SYSTEM_ROLE: "System address",
  FREE_PROVIDER: "Free provider",
  DISPOSABLE: "Disposable",
  PRIVACY_RELAY: "Private relay",
  UNKNOWN: "Personal / business",
};

export const MAILBOX = {
  MAILBOX_ACCEPTED: { label: "Confirmed", tone: "green" },
  MAILBOX_NOT_FOUND: { label: "Does not exist", tone: "red" },
  ACCEPT_ALL_CONFIRMED: { label: "Catch-all", tone: "amber" },
  MAILBOX_INCONCLUSIVE: { label: "Inconclusive", tone: "amber" },
  MAILBOX_POLICY_BLOCKED: { label: "Refused check", tone: "amber" },
  MAILBOX_TEMPORARY_FAILURE: { label: "Unknown", tone: "amber" },
  MAILBOX_UNCHECKED: { label: "Not checked", tone: "slate" },
};
