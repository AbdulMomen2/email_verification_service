// Labels, tones and explanations for verifier and finder results.

// Spec 5.12 taxonomy, shared by the verifier and the finder.
export const VERIFY_STATUS = {
  valid: { label: "Valid", tone: "green", help: "The mail server confirmed this mailbox exists." },
  invalid: { label: "Invalid", tone: "red", help: "The address cannot receive mail." },
  accept_all: { label: "Accept-all", tone: "amber", help: "The domain accepts every address, so the mailbox cannot be proven. The score says how likely it is to deliver; keep low-confidence accept-all addresses to about 2–5% of a list." },
  risky: { label: "Risky", tone: "amber", help: "Might deliver, but not a safe cold target: role address, disposable domain, full mailbox, likely typo or a low-score accept-all." },
  unknown: { label: "Unknown", tone: "slate", help: "No answer about the mailbox (greylisted, blocked or timed out). Not billed; retried when possible." },
  do_not_mail: { label: "Do not mail", tone: "red", help: "This address is on the suppression list." },
};

export const FIND_STATUS = {
  not_found: { label: "Not found", tone: "red", help: "No address can be returned for this person; the sub-status says why." },
  existing_email: { label: "Existing email", tone: "blue", help: "The row already had an email; it was verified." },
};

export const ALL_STATUS = { ...VERIFY_STATUS, ...FIND_STATUS };

export function statusMeta(status) {
  return ALL_STATUS[status] || { label: (status || "—").replaceAll("_", " "), tone: "slate", help: "" };
}

export const STEP_LABELS = {
  name: "Name",
  domain: "Company domain",
  syntax: "Syntax",
  cache: "Cache",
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
  verify: "Verification",
  suppression: "Suppression list",
  catch_all_score: "Accept-all score",
  domain_guess: "Domain guess",
  verdict: "Verdict",
};

export const OUTCOME_TONE = { pass: "green", fail: "red", warn: "amber", skip: "slate", info: "blue" };

export const stepLabel = name => STEP_LABELS[name] || name.replaceAll("_", " ");

export const SUB_STATUS = {
  smtp_accepted: "Mail server accepted the mailbox",
  catch_all_resolved: "Accept-all, resolved by evidence",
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
  greylisted: "Greylisted or rate-limited (retry later)",
  blocked: "Probe blocked by server policy",
  timeout: "Timed out",
  cannot_verify: "Server would not say",
  infra_error: "Our probe infrastructure was refused",
  suppressed: "On the suppression list",
  all_candidates_rejected: "Every likely address was rejected",
  no_work_email_likely: "Role unlikely to have a work mailbox",
  ambiguous_person: "Several people share this name",
  personal_domain: "Personal mail domain (Gmail, Outlook…)",
  person_required: "A person's name is required",
  domain_unresolved: "No company domain found",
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
  ["alias", "Alias / call name"],
  ["title", "Job title"],
  ["country", "Country"],
  ["company_size", "Company size"],
  ["industry", "Industry"],
  ["linkedin_url", "Profile URL"],
  ["phone", "Phone"],
];

export function modesFor(fields) {
  const has = key => fields[key] !== null && fields[key] !== undefined && fields[key] !== "";
  // A first name alone works too: single-name people (spec NAME-10).
  const name = has("full_name") || has("first_name");
  const direct = has("domain") || has("website") || has("email");
  const modes = [];
  if (has("email")) modes.push("verify");
  if (name && (direct || has("company"))) modes.push("find");
  if (modes.includes("verify") && modes.includes("find")) modes.push("find_missing");
  // Only a company name: domains are guessed and confirmed, which finds fewer people.
  return { modes, nameOnlyCompany: name && !direct && has("company") };
}

export const MODES = {
  verify: { label: "Verify emails", help: "Check every address in the email column." },
  find: { label: "Find emails", help: "Find each person's work email, verified." },
  find_missing: { label: "Find missing, verify the rest", help: "Verify rows that have an email; find the others." },
};

// Pipeline stages shown on the job page.
export function stagesFor(job) {
  const order = ["queued", "processing", "retrying", "completed"];
  const status = job?.status;
  let current = "queued";
  if (status === "running") current = job.stage?.startsWith("retrying") ? "retrying" : "processing";
  if (status === "retry_wait") current = "retrying";
  if (["completed", "failed", "cancelled"].includes(status)) current = "completed";
  const index = order.indexOf(current);
  return order.map((key, i) => ({ key, state: i < index ? "done" : i === index ? (status === "failed" ? "failed" : status === "cancelled" ? "cancelled" : status === "completed" ? "done" : "active") : "todo" }));
}
