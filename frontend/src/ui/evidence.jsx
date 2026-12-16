import { Ban, CircleAlert, CircleCheck, CircleDashed, CircleX, Clock, Info } from "lucide-react";
import { date } from "../lib/format.js";
import { providerLabel, sourceLabel, statusMeta, stepDetail, stepLabel, subStatus } from "../lib/verdict.js";
import { Badge, cx } from "./kit.jsx";

const STATUS_ICON = { valid: CircleCheck, invalid: CircleX, not_found: CircleX, do_not_mail: Ban, unknown: CircleDashed };

export function StatusBadge({ status, title, pending }) {
  if (pending) return <Badge tone="blue" title="The mail server has not given a final answer. It is asked again automatically."><Clock className="size-3.5" aria-hidden="true" />Waiting</Badge>;
  const meta = statusMeta(status);
  const Icon = STATUS_ICON[status] || CircleAlert;
  return <Badge tone={meta.tone} title={title || meta.help}><Icon className="size-3.5" aria-hidden="true" />{meta.label}</Badge>;
}

export function Confidence({ value }) {
  if (value === null || value === undefined) return <span className="text-muted">—</span>;
  const tone = value >= 85 ? "bg-emerald-500" : value >= 50 ? "bg-amber-500" : "bg-rose-500";
  return (
    <span className="inline-flex items-center gap-2 tabular-nums" title={`${value} out of 100`}>
      <span className="h-1 w-10 overflow-hidden rounded-full bg-raised" aria-hidden="true"><span className={cx("block h-full rounded-full", tone)} style={{ width: `${value}%` }} /></span>
      {value}
    </span>
  );
}

const STEP_ICON = {
  pass: [CircleCheck, "text-emerald-500", "Passed"], fail: [CircleX, "text-rose-500", "Failed"],
  warn: [CircleAlert, "text-amber-500", "Warning"], info: [Info, "text-muted", "Information"], skip: [CircleDashed, "text-muted", "Skipped"],
};

// Every check the engine ran, in order. The verdict itself is already in the header.
export function StepList({ steps = [] }) {
  const shown = steps.filter(step => step.name !== "verdict");
  if (!shown.length) return null;
  return (
    <ol className="space-y-2.5">
      {shown.map((step, index) => {
        const [Icon, tone, label] = STEP_ICON[step.outcome] || STEP_ICON.info;
        return (
          <li key={`${step.name}-${index}`} className="flex gap-2.5">
            <Icon className={cx("mt-0.5 size-4 shrink-0", tone)} role="img" aria-label={label} />
            <div className="min-w-0 text-[13px]">
              <p className="font-medium">{stepLabel(step.name)}</p>
              {step.detail && <p className="break-words text-muted">{stepDetail(step.detail)}</p>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function Section({ title, children }) {
  return <section className="border-t border-line py-4"><h3 className="mb-3 text-[13px] font-semibold">{title}</h3>{children}</section>;
}

export function Facts({ items }) {
  const shown = items.filter(item => item && item[1] !== null && item[1] !== undefined && item[1] !== "" && item[1] !== "—");
  return (
    <dl className="space-y-2 text-[13px]">
      {shown.map(([label, value]) => (
        <div key={label} className="flex gap-4"><dt className="w-28 shrink-0 text-muted">{label}</dt><dd className="min-w-0 flex-1 break-words">{value}</dd></div>
      ))}
    </dl>
  );
}

export function resultFacts(result, nextCheck) {
  const mailbox = result.mode === "find" ? result.verification || {} : result;
  const traits = [
    mailbox.free_provider && "Free email provider", mailbox.role && "Role inbox", mailbox.disposable && "Disposable",
    (result.is_catch_all ?? mailbox.is_catch_all) && "Accepts every address",
  ].filter(Boolean);
  return [
    ["Confidence", result.confidence === null || result.confidence === undefined ? null : <Confidence value={result.confidence} />],
    ["Provider", result.provider_class && providerLabel(result.provider_class)],
    ["Mail server", mailbox.mx_host],
    ["Server reply", mailbox.smtp_code && [mailbox.smtp_code, mailbox.smtp_reply].filter(Boolean).join(" ")],
    ["Address type", traits.join(", ")],
    result.mode === "find" && ["Email pattern", result.pattern],
    result.mode === "find" && ["Based on", result.source && sourceLabel(result.source)],
    ["Checked", result.verified_at && `${date(result.verified_at)}${result.from_cache ? " (saved answer)" : ""}`],
    nextCheck && ["Next check", date(nextCheck)],
  ];
}

const SOURCE_TYPE = { company_site: "Company website", press: "Company press page" };
const pagePath = url => { try { const { host, pathname } = new URL(url); return host + (pathname === "/" ? "" : pathname); } catch { return url; } };

// Where a found address comes from: the pages that publish it, or the addresses it follows.
export function Sources({ evidence = [] }) {
  return (
    <ul className="space-y-3 text-[13px]">
      {evidence.map((item, index) => (
        <li key={item.source_url || index}>
          {item.source_type === "domain_pattern" ? (
            <><p className="font-medium">Same pattern as {item.people === 1 ? "another address" : `${item.people} addresses`} at this company</p><p className="text-muted">{item.pattern}, {item.people} of {item.known_people} known</p></>
          ) : (
            <>
              <p className="font-medium">{SOURCE_TYPE[item.source_type] || item.source_type}</p>
              <a href={/^https?:/.test(item.source_url) ? item.source_url : undefined} target="_blank" rel="noreferrer" className="break-all text-link hover:underline">{pagePath(item.source_url)}</a>
              {item.last_seen_at && <p className="text-muted">Last seen {date(item.last_seen_at)}</p>}
            </>
          )}
        </li>
      ))}
    </ul>
  );
}

export function CandidateTable({ candidates = [] }) {
  if (!candidates.length) return null;
  return (
    <ul className="divide-y divide-line text-[13px]">
      {candidates.map(candidate => (
        <li key={candidate.email} className="flex items-center justify-between gap-3 py-2">
          <span className="min-w-0 break-all">{candidate.email}</span>
          <StatusBadge status={candidate.status} title={subStatus(candidate.sub_status)} />
        </li>
      ))}
    </ul>
  );
}
