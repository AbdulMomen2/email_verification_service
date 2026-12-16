// What the user typed, before anything is sent.
const EMAIL = /^[^\s@]+@[^\s@]+$/;
const DOMAIN = /^(?=.{3,253}$)([\p{L}\p{N}]([\p{L}\p{N}-]{0,61}[\p{L}\p{N}])?\.)+[\p{L}][\p{L}\p{N}-]{1,62}$/u;

// Accepts pasted columns, "Jane <jane@acme.com>", commas, semicolons and new lines.
export function parseEmails(text) {
  const tokens = (text || "").split(/[\s,;<>"]+/).filter(Boolean);
  const emails = [];
  const seen = new Set();
  let duplicates = 0;
  let ignored = 0;
  for (const token of tokens) {
    const email = token.replace(/^mailto:/i, "").replace(/[.)]+$/, "");
    if (!email.includes("@")) {
      ignored += 1;
    } else if (seen.has(email.toLowerCase())) {
      duplicates += 1;
    } else {
      seen.add(email.toLowerCase());
      emails.push(email);
    }
  }
  return { emails, duplicates, ignored };
}

// One company box: a domain, website, work email or name.
export function parseCompany(text) {
  const value = (text || "").trim();
  if (!value) return null;
  if (EMAIL.test(value)) return { field: "email", value };
  if (/^https?:\/\//i.test(value) || (/[/]/.test(value) && DOMAIN.test(value.split("/")[0]))) return { field: "website", value };
  const bare = value.toLowerCase().replace(/^@/, "").replace(/\.$/, "");
  if (DOMAIN.test(bare)) return { field: "domain", value: bare };
  return { field: "company", value };
}

export const COMPANY_FIELD = { domain: "Domain", website: "Website", email: "Work email", company: "Company name" };
