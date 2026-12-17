import { Ban, MailX, RefreshCw } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api.js";
import { date, number } from "../lib/format.js";
import { statusMeta, subStatus } from "../lib/verdict.js";
import { CandidateTable, Facts, resultFacts, Section, Sources, StatusBadge, StepList } from "./evidence.jsx";
import { Button, Confirm, CopyButton, cx, ErrorNote, Menu, Spinner, useLoad, useToast } from "./kit.jsx";

export const resultEmail = result => (result.mode === "find" ? result.email : result.normalized || result.email);

// Where the score of an address at an accept-all company comes from.
function scoreNote({ reasons = [], verification }) {
  const all = [...reasons, ...(verification?.reasons || [])];
  const sends = all.find(item => item.startsWith("measured_on:"))?.split(":")[1];
  if (sends) return `The score is the share delivered in ${number(Number(sends))} real sends to addresses like this.`;
  return all.includes("score_is_an_estimate") ? "The score is an estimate. This company’s server accepts every address, so it can’t confirm one." : "";
}

// Everything known about one result. Used by Find, Verify and list rows.
export function ResultBody({ result, pending, nextCheck, failed, heading, onSuggestion, children }) {
  const [tab, setTab] = useState("details");
  const email = resultEmail(result);
  const meta = statusMeta(result.status);
  return (
    <>
      <div className="pb-4">
        {heading && <p className="text-[13px] text-muted">{heading}</p>}
        <div className="flex items-start gap-1">
          <p className="min-w-0 flex-1 break-all text-base font-semibold">{email || "No email found"}</p>
          {email && <CopyButton value={email} label="Copy email" />}
        </div>
        <div className="mt-2"><StatusBadge status={result.status} pending={pending} /></div>
        <p className="mt-2 text-[13px] text-muted" aria-live="polite">
          {failed ? "The check stopped after several errors. Check it again."
            : pending ? `No final answer yet. ${nextCheck ? `The next check is at ${date(nextCheck)}.` : "This page updates when it arrives."}`
              : `${subStatus(result.sub_status)}. ${meta.help}`}
        </p>
        {scoreNote(result) && <p className="mt-2 text-[13px] text-muted">{scoreNote(result)}</p>}
        {result.replaces && <p className="mt-3 break-words rounded-lg border border-line px-3 py-2 text-[13px]">Replaces {result.replaces.email} from your file. {subStatus(result.replaces.sub_status)}.</p>}
        {result.did_you_mean && (
          <p className="mt-3 rounded-lg border border-line px-3 py-2 text-[13px]">
            Did you mean <button type="button" className="font-medium text-link hover:underline" onClick={() => onSuggestion(result.did_you_mean)}>{result.did_you_mean}</button>?
          </p>
        )}
      </div>
      <div role="tablist" aria-label="Result" className="mb-1 inline-flex rounded-lg bg-raised p-0.5">
        {[["details", "Details"], ["activity", "Activity"]].map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)} className={cx("h-7 rounded-md px-3 text-[13px] font-medium", tab === key ? "bg-canvas text-ink" : "text-muted hover:text-ink")}>{label}</button>
        ))}
      </div>
      {tab === "details" ? (
        <div role="tabpanel">
          <div className="py-4"><Facts items={resultFacts(result, pending && nextCheck)} /></div>
          {result.evidence?.length > 0 && <Section title="Source"><Sources evidence={result.evidence} /></Section>}
          {result.candidates?.length > 0 && <Section title="Addresses tried"><CandidateTable candidates={result.candidates} /></Section>}
          {result.steps?.length > 0 && <Section title="Checks"><StepList steps={result.steps} /></Section>}
          {children}
        </div>
      ) : <div role="tabpanel" className="py-3">{email?.includes("@") ? <History email={email} result={result.mode === "find" ? result.verification || result : result} key={`${email}-${result.verified_at}`} /> : <p className="text-[13px] text-muted">There is no address to show activity for.</p>}</div>}
    </>
  );
}

// Every time a mail server was asked about this address, newest first.
function History({ email, result }) {
  const { data, error, reload } = useLoad(() => api("/svc/verify/history", { method: "POST", body: { email, limit: 50 } }), [email]);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (!data) return <Spinner />;
  if (!data.attempts.length && result.smtp_code && result.verified_at) {
    return <div className="flex items-center justify-between gap-3 text-[13px]"><span className="text-muted">{date(result.verified_at)}</span><StatusBadge status={result.status} /></div>;
  }
  if (!data.attempts.length) return <p className="text-[13px] text-muted">No mail server has been asked about this address.</p>;
  return (
    <ul className="divide-y divide-line text-[13px]">
      {data.attempts.map((attempt, index) => (
        <li key={index} className="py-2.5">
          <div className="flex items-center justify-between gap-3"><span className="text-muted">{date(attempt.verified_at)}</span><StatusBadge status={attempt.status} /></div>
          <p className="mt-1 break-words">{[attempt.smtp_code, attempt.reply_text].filter(Boolean).join(" ") || subStatus(attempt.sub_status)}</p>
          <p className="text-muted">{[attempt.mx_used, attempt.latency_ms !== null && `${attempt.latency_ms} ms`].filter(Boolean).join(", ")}</p>
        </li>
      ))}
    </ul>
  );
}

export const blockedMessage = ({ added, already_present: already }) => [
  [`${number(added)} blocked`, already && `${number(already)} already blocked`].filter(Boolean).join(", "), { label: "View blocked", href: "#/suppression" }];

export async function copyEmails(emails, toast) {
  try { await navigator.clipboard.writeText(emails.join("\n")); } catch { throw new Error("The browser blocked copying. Use Export instead."); }
  toast.success(emails.length === 1 ? "Email copied" : `${number(emails.length)} emails copied`);
}

// Block or report an address. `onDone` refreshes whatever list is behind the drawer.
export function AddressActions({ email, onDone, onRecheck, busy, extra = [] }) {
  const toast = useToast();
  const [asking, setAsking] = useState(null);
  async function block() {
    await api("/suppressions", { method: "POST", body: { scope: "EMAIL", value: email, reason: "" } });
    toast.success(`${email} is blocked`, { label: "View blocked", href: "#/suppression" });
    onDone();
  }
  async function bounce() {
    await api("/svc/bounces", { method: "POST", body: { emails: [email] } });
    toast.success("Bounce recorded");
    if (onRecheck) onRecheck(); else onDone();
  }
  return (
    <>
      {onRecheck && <Button size="sm" icon={RefreshCw} busy={busy} onClick={onRecheck}>Check again</Button>}
      {(email || extra.length > 0) && (
        <Menu label="More" items={[
          email && { label: "Report a bounce", icon: MailX, onSelect: () => setAsking("bounce") },
          email && { label: "Block this address", icon: Ban, onSelect: () => setAsking("block") },
          ...extra,
        ]} />
      )}
      <Confirm open={asking === "block"} onClose={() => setAsking(null)} onConfirm={block} danger={false} confirmLabel="Block address" title="Block this address?">
        <p className="break-all">{email} will no longer be checked, found or exported in this workspace. You can unblock it on the Blocked page.</p>
      </Confirm>
      <Confirm open={asking === "bounce"} onClose={() => setAsking(null)} onConfirm={bounce} danger={false} confirmLabel="Report bounce" title="Report a bounce?">
        <p className="break-all">Use this when a message to {email} was returned as undeliverable. The address becomes invalid in this workspace, and this can’t be undone here.</p>
      </Confirm>
    </>
  );
}
