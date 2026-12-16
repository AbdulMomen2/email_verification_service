// Small domain-specific pieces: status badges and reason explanations.
import { CAMPAIGN_STATES, DECISIONS, MAILBOX, number, RELEASE_STATES, RUN_STATES, reason } from "../lib/format.js";
import { Badge } from "./kit.jsx";

export const DecisionBadge = ({ value }) => {
  const meta = DECISIONS[value || "UNVERIFIED"] || DECISIONS.UNVERIFIED;
  return <Badge tone={meta.tone} title={meta.help}>{meta.label}</Badge>;
};

export const RunBadge = ({ state }) => {
  const meta = RUN_STATES[state] || { label: state || "—", tone: "slate" };
  return <Badge tone={meta.tone}>{state === "PROCESSING" && <span className="size-1.5 animate-pulse rounded-full bg-current" />}{meta.label}</Badge>;
};

export const ReleaseBadge = ({ state }) => {
  const meta = RELEASE_STATES[state] || { label: state, tone: "slate" };
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
};

export const CampaignBadge = ({ state }) => {
  const meta = CAMPAIGN_STATES[state] || { label: state, tone: "slate" };
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
};

export const MailboxBadge = ({ value }) => {
  const meta = MAILBOX[value] || { label: reason(value) || "Not checked", tone: "slate" };
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
};

export function ReasonList({ codes = [], hide = ["SYNTAX_OK"] }) {
  const shown = codes.filter(code => !hide.includes(code));
  if (!shown.length) return <span className="text-slate-400">—</span>;
  return (
    <ul className="space-y-0.5">
      {shown.map(code => <li key={code} className="text-xs text-slate-600 dark:text-slate-300" title={code}>• {reason(code)}</li>)}
    </ul>
  );
}

const PROFILE_SUMMARY = {
  "conservative": "Strict — personal business addresses only",
  "business-roles": "Allows role inboxes, no free providers",
  "logistics-outreach": "Logistics — role inboxes and free providers allowed",
};

export function ProfileOptions({ profiles }) {
  return (profiles || []).map(profile => (
    <option key={profile.name} value={profile.name}>
      {profile.name} ({profile.version}) — {PROFILE_SUMMARY[profile.name] || profile.description}
    </option>
  ));
}

// Each hold or blocker names who acts and what to do next.
export function Holds({ items, tone = "amber" }) {
  if (!items?.length) return null;
  return (
    <ul className="space-y-2">
      {items.map(item => (
        <li key={item.code} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="text-sm font-medium">{item.label}</span>
            <span className="flex items-center gap-2">
              {item.count !== undefined && <Badge tone={tone}>{number(item.count)}</Badge>}
              <Badge tone="slate">{item.owner}</Badge>
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{item.next_action}</p>
        </li>
      ))}
    </ul>
  );
}
