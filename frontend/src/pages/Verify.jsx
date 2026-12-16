import { useState } from "react";
import { api } from "../lib/api.js";
import { Button, Card, ErrorNote, Field, PageHeader, Textarea, useLoad } from "../ui/kit.jsx";
import { Confidence, ProbeBanner, StatusBadge, StepTimeline, VerifyFacts } from "../ui/evidence.jsx";

const MAX = 100;

export function parseEmails(text) {
  return [...new Set(text.split(/[\s,;]+/).map(value => value.trim()).filter(Boolean))];
}

export default function Verify() {
  const health = useLoad(() => api("/svc/probe/health"), []);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [results, setResults] = useState([]);
  const [open, setOpen] = useState(null);
  const emails = parseEmails(text);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const body = await api("/svc/verify", { method: "POST", body: { emails: emails.slice(0, MAX) } });
      setResults(body.results);
      setOpen(body.results.length === 1 ? 0 : null);
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Verify emails"
        description="Checks syntax, domain, DNS, the mail provider and the mailbox itself over SMTP, without sending a message. For files, use Lists & jobs." />
      <ProbeBanner health={health.data} />
      <Card>
        <Field label="Email addresses" hint={`One or more, separated by lines, commas or spaces. Up to ${MAX} at a time.`}>
          <Textarea rows={4} value={text} onChange={event => setText(event.target.value)} placeholder="jane.doe@acme.com" />
        </Field>
        <div className="mt-3 flex items-center gap-3">
          <Button variant="primary" busy={busy} disabled={!emails.length} onClick={run}>
            {busy ? "Verifying…" : `Verify ${emails.length || ""}`.trim()}
          </Button>
          {emails.length > MAX && <span className="text-xs text-amber-600">Only the first {MAX} are checked.</span>}
        </div>
      </Card>
      <div className="mt-4"><ErrorNote error={error} /></div>
      {results.length > 0 && (
        <Card className="mt-4" padded={false} title="Results" subtitle="Select a result to see every check behind it.">
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {results.map((result, index) => (
              <li key={`${result.email}-${index}`}>
                <button type="button" onClick={() => setOpen(open === index ? null : index)}
                  className="flex w-full flex-wrap items-center gap-3 px-5 py-3 text-left hover:bg-slate-50 dark:hover:bg-slate-800/50">
                  <span className="min-w-0 flex-1 truncate font-mono text-sm">{result.email}</span>
                  <Confidence value={result.confidence} />
                  <StatusBadge status={result.status} />
                </button>
                {open === index && (
                  <div className="space-y-4 bg-slate-50/60 px-5 py-4 dark:bg-slate-950/30">
                    <VerifyFacts result={result} />
                    <StepTimeline steps={result.steps} />
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}
