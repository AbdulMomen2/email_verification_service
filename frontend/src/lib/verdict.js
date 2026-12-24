import { date, number, reason } from "./format.js";

// Labels, tones and explanations for verifier and finder results.

// Spec 5.12 taxonomy, shared by the verifier and the finder.
export const VERIFY_STATUS = {
  valid: { label: "Valid", tone: "green", help: "The mail server confirmed this mailbox exists." },
  invalid: { label: "Invalid", tone: "red", help: "The address cannot receive mail." },
  accept_all: { label: "Accept-all", tone: "amber", help: "The domain accepts every address, so this mailbox can’t be confirmed. The score estimates how likely it is to exist." },
  risky: { label: "Risky", tone: "amber", help: "Mail may be delivered, but the address is a role inbox, disposable, full, or can’t be confirmed." },
  unknown: { label: "Unknown", tone: "slate", help: "The mail server gave no definite answer." },
  do_not_mail: { label: "Blocked", tone: "red", help: "It is not checked or exported." },
};

export const FIND_STATUS = {
  not_found: { label: "Not found", tone: "red", help: "No address could be confirmed for this person." },
  existing_email: { label: "Existing email", tone: "blue", help: "The row already had an email, so it was verified." },
};

export const ALL_STATUS = { ...VERIFY_STATUS, ...FIND_STATUS };

export function statusMeta(status) {
  return ALL_STATUS[status] || { label: (status || "—").replaceAll("_", " "), tone: "slate", help: "" };
}

export const STEP_LABELS = {
  name: "Name",
  domain: "Company domain",
  syntax: "Syntax",
  cache: "Saved answer",
  domain_signals: "Domain signals",
  dns: "DNS / MX",
  provider: "Mail provider",
  smtp: "SMTP",
  smtp_connect: "SMTP connection",
  catch_all_control: "Catch-all test",
  rcpt: "Mailbox check",
  mail_server: "Mail server",
  website: "Company website",
  pattern_learning: "Pattern learning",
  candidates: "Candidates",
  person: "Person",
  verify: "Verification",
  suppression: "Blocked list",
  catch_all_score: "Accept-all score",
  second_opinion: "Second opinion",
  domain_guess: "Domain guess",
  verdict: "Verdict",
};

export const OUTCOME_TONE = { pass: "green", fail: "red", warn: "amber", skip: "slate", info: "blue" };

export const stepLabel = name => STEP_LABELS[name] || name.replaceAll("_", " ");

export const SUB_STATUS = {
  smtp_accepted: "Mail server accepted the mailbox",
  catch_all_resolved: "Accept-all, resolved by evidence",
  catch_all_confirmed: "Accept-all domain, confirmed by a second opinion",
  server_silent_confirmed: "Server would not answer; confirmed by a second opinion",
  mailbox_not_found: "Mailbox does not exist",
  mailbox_disabled: "Mailbox disabled",
  no_mail_host: "Domain cannot receive mail",
  bad_syntax: "Not a valid address",
  catch_all_medium_confidence: "Accept-all domain, medium confidence",
  catch_all_low_confidence: "Accept-all domain, low confidence",
  role_based: "Role address (info@, sales@…)",
  disposable: "Disposable domain",
  mailbox_full: "Mailbox full",
  possible_typo: "Likely typo in the domain",
  possible_trap: "Possible spam trap",
  greylisted: "The server asked to try again later",
  blocked: "The server’s policy refused the check",
  timeout: "The server did not answer in time",
  cannot_verify: "The server does not reveal whether mailboxes exist",
  infra_error: "The mail server refused this server’s IP address",
  suppressed: "This address must not be contacted",
  all_candidates_rejected: "Every likely address was rejected",
  no_work_email_likely: "This kind of job rarely comes with a company mailbox",
  ambiguous_person: "Several people at this company share this name",
  personal_domain: "Personal mail domain (Gmail, Outlook…)",
  person_required: "This row has no person’s name",
  latin_name_required: "Enter this name in Latin letters, as the person spells it",
  domain_unresolved: "No company domain found",
  internal_error: "The check failed on our side",
};

export const subStatus = value => SUB_STATUS[value] || (value || "").replaceAll("_", " ");

// Field choices for the column-mapping step.
export const FIELDS = [
  ["email", "Email"],
  ["full_name", "Full name"],
  ["first_name", "First name"],
  ["last_name", "Last name"],
  ["company", "Company"],
  ["domain", "Company domain"],
  ["website", "Website"],
  ["middle_name", "Middle name"],
  ["alias", "Nickname"],
  ["title", "Job title"],
  ["country", "Country"],
  ["company_size", "Company size"],
  ["industry", "Industry"],
  ["linkedin_url", "Profile URL"],
  ["phone", "Phone"],
];

// What "Find & verify" can do with these columns.
export function planFor(fields) {
  const has = key => fields[key] !== null && fields[key] !== undefined && fields[key] !== "";
  // A first name alone works too: single-name people (spec NAME-10).
  const name = has("full_name") || has("first_name");
  const company = has("domain") || has("website") || has("company");
  return {
    verify: has("email"),
    find: name && (company || has("email")),
    // Without the emails there must still be something that names the company.
    canIgnoreEmails: has("email") && name && company,
    // Only a company name: domains are guessed and confirmed, which finds fewer people.
    nameOnlyCompany: name && has("company") && !has("domain") && !has("website") && !has("email"),
  };
}

export const MODES = { verify: "Verify emails", find: "Find emails", find_missing: "Find & verify" };

// Statuses in the order people act on them.
export const STATUS_ORDER = ["valid", "accept_all", "risky", "unknown", "invalid", "not_found", "do_not_mail"];

// What to do with a result: the detailed statuses in four groups, as the server sends them.
export const GROUPS = [
  ["safe", "Safe to send", "green", ["valid"]],
  ["risky", "Risky", "amber", ["accept_all", "risky"]],
  ["dont_send", "Don’t send", "red", ["invalid", "not_found", "do_not_mail"]],
  ["unknown", "Unknown", "slate", ["unknown"]],
];

const PROVIDERS = {
  google: "Google", microsoft365: "Microsoft 365", outlook_consumer: "Outlook.com", yahoo: "Yahoo", icloud: "iCloud",
  gmx: "GMX", proton: "Proton", zoho: "Zoho", fastmail: "Fastmail", yandex: "Yandex", godaddy: "GoDaddy", ionos: "IONOS",
  ovh: "OVH", namecheap: "Namecheap", rackspace: "Rackspace", self_hosted: "Own mail server", proofpoint: "Proofpoint",
  mimecast: "Mimecast", barracuda: "Barracuda", cisco: "Cisco", broadcom: "Broadcom", forcepoint: "Forcepoint",
  sophos: "Sophos", trendmicro: "Trend Micro", none: "None",
};
export const providerLabel = value => (value ? PROVIDERS[value] || value.replaceAll("_", " ") : "—");

// Engine details carry codes (MX_PRESENT, self_hosted); show them in words.
export const stepDetail = text => (text || "")
  .replace(/\b[A-Z]+(?:_[A-Z]+)+\b/g, code => reason(code))
  .replace(/\bself_hosted\b/g, "own mail server")
  .replace(/\d{4}-\d\d-\d\dT[\d:.]+(?:\+00:00|Z)/g, stamp => date(stamp));

const SOURCE = {
  prior: "Common email patterns", learned_pattern: "The company’s usual pattern", published: "Published on the company website",
  website: "Company website", input: "Your list",
};
export const sourceLabel = value => (value ? SOURCE[value] || value.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()) : "—");

export const jobActive = job => ["queued", "running", "retry_wait"].includes(job?.status);

const PAUSE = {
  credits: ["no credits left", "Paused because there are no credits left. The rest is checked as soon as credits are added."],
  invalid: ["too many addresses that don’t exist", "Stopped because most of the first addresses don’t exist. Checking more like these makes mail servers refuse us. Remove old or guessed addresses and upload the rest as a new list."],
  opted_out: ["too many people who opted out", "Stopped because too many people in this list asked not to be contacted. Remove them and upload the rest as a new list."],
};
export const pauseReason = job => PAUSE[job.pause_reason] || ["paused", "This list is paused."];
export const jobPaused = job => job?.status === "paused";

// One line about where a list stands.
export function jobSummary(job) {
  const rows = `${number(job.total)} ${job.total === 1 ? "row" : "rows"}`;
  if (job.status === "queued") return `${rows}, waiting to start`;
  if (job.status === "running") return `${number(job.processed)} of ${rows}`;
  if (job.status === "retry_wait") return `${rows}, some being retried`;
  if (job.status === "paused") return `Paused at ${number(job.processed)} of ${rows}`;
  if (job.status === "failed") return `Stopped at ${number(job.processed)} of ${rows}`;
  if (job.status === "cancelled" && job.processed < job.total) return `Cancelled at ${number(job.processed)} of ${rows}`;
  const good = (job.counts?.valid || 0);
  return `${rows}, ${number(good)} valid`;
}
