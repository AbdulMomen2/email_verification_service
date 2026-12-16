import { Ban, MailX, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { date } from "../lib/format.js";
import { providerLabel, statusMeta, subStatus } from "../lib/verdict.js";
import { CandidateTable, Facts, resultFacts, Section, StatusBadge, StepList } from "./evidence.jsx";
import { Button, Confirm, CopyButton, Menu, Spinner, useToast } from "./kit.jsx";

export const resultEmail = result => (result.mode === "find" ? result.email : result.normalized || result.email);

// Everything known about one result. Used by Find, Verify and list rows.
export function ResultBody({ result, pending, nextCheck, failed, heading, onSuggestion }) {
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
        {result.did_you_mean && (
          <p className="mt-3 rounded-lg border border-line px-3 py-2 text-[13px]">
            Did you mean <button type="button" className="font-medium text-link hover:underline" onClick={() => onSuggestion(result.did_you_mean)}>{result.did_you_mean}</button>?
          </p>
        )}
      </div>
      <Section title="Details"><Facts items={resultFacts(result, pending && nextCheck)} /></Section>
      {result.candidates?.length > 0 && <Section title="Addresses tried"><CandidateTable candidates={result.candidates} /></Section>}
      {result.steps?.length > 0 && <Section title="Checks"><StepList steps={result.steps} /></Section>}
      {email && <History email={email} key={`${email}-${result.verified_at}`} />}
    </>
  );
}

function History({ email }) {
  const [state, setState] = useState({ open: false });
  useEffect(() => {
    if (!state.open || state.attempts || state.error) return undefined;
    let active = true;
    api("/svc/verify/history", { method: "POST", body: { email, limit: 20 } }).then(
      body => active && setState({ open: true, attempts: body.attempts }),
      error => active && setState({ open: true, error }),
    );
    return () => { active = false; };
  }, [state, email]);
  return (
    <Section title="Mail server history">
      {!state.open && <Button size="sm" onClick={() => setState({ open: true })}>Show past checks</Button>}
      {state.open && !state.attempts && !state.error && <Spinner />}
      {state.error && <p className="text-[13px] text-rose-600 dark:text-rose-400">{state.error.message} <button type="button" className="underline" onClick={() => setState({ open: true })}>Try again</button></p>}
      {state.attempts?.length === 0 && <p className="text-[13px] text-muted">No mail server has been asked about this address.</p>}
      {state.attempts?.length > 0 && (
        <ul className="divide-y divide-line text-[13px]">
          {state.attempts.map((attempt, index) => (
            <li key={index} className="py-2">
              <div className="flex items-center justify-between gap-3"><span className="text-muted">{date(attempt.verified_at)}</span><StatusBadge status={attempt.status} /></div>
              <p className="mt-1 break-words text-muted">{[attempt.smtp_code, attempt.reply_text, attempt.provider_class && providerLabel(attempt.provider_class)].filter(Boolean).join(" · ") || subStatus(attempt.sub_status)}</p>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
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
        <Menu up align="left" label="More" items={[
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
