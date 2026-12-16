import { useState } from "react";
import { api } from "../lib/api.js";
import { statusMeta, subStatus } from "../lib/verdict.js";
import { Button, Card, ErrorNote, Field, Input, KeyValue, PageHeader, useLoad } from "../ui/kit.jsx";
import { CandidateTable, Confidence, ProbeBanner, StatusBadge, StepTimeline } from "../ui/evidence.jsx";

const EMPTY = { full_name: "", domain: "", website: "", company: "", email: "" };

export default function Find() {
  const health = useLoad(() => api("/svc/probe/health"), []);
  const [person, setPerson] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const set = key => event => setPerson(current => ({ ...current, [key]: event.target.value }));
  const ready = person.full_name.trim().split(/\s+/).length >= 2
    && (person.domain || person.website || person.email || person.company);

  async function run(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setResult((await api("/svc/find", { method: "POST", body: { person } })).result);
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Find an email"
        description="Give a person's name and their company. Oikko learns the company's address pattern, checks likely addresses with the mail server, and reports only what the server confirms as verified." />
      <ProbeBanner health={health.data} />
      <Card>
        <form onSubmit={run} className="grid gap-4 sm:grid-cols-2">
          <Field label="Person's full name" hint="First and last name, e.g. Jane Doe">
            <Input value={person.full_name} onChange={set("full_name")} placeholder="Jane Doe" required />
          </Field>
          <Field label="Company domain" hint="Best: the domain their email uses">
            <Input value={person.domain} onChange={set("domain")} placeholder="acme.com" />
          </Field>
          <Field label="…or company website">
            <Input value={person.website} onChange={set("website")} placeholder="https://www.acme.com" />
          </Field>
          <Field label="…or any work email at the company">
            <Input value={person.email} onChange={set("email")} placeholder="info@acme.com" />
          </Field>
          <Field label="…or company name" hint="The domain is guessed and confirmed; lower coverage">
            <Input value={person.company} onChange={set("company")} placeholder="Acme Logistics LLC" />
          </Field>
          <div className="flex items-end">
            <Button type="submit" variant="primary" busy={busy} disabled={!ready}>{busy ? "Searching…" : "Find email"}</Button>
          </div>
        </form>
      </Card>
      <div className="mt-4"><ErrorNote error={error} /></div>
      {result && (
        <div className="mt-4 grid gap-4 lg:grid-cols-5">
          <Card className="lg:col-span-2" title="Result" subtitle={subStatus(result.sub_status) + (statusMeta(result.status).help ? " — " + statusMeta(result.status).help : "")}
            actions={<StatusBadge status={result.status} />}>
            <p className="break-all font-mono text-lg text-slate-900 dark:text-white">{result.email || "—"}</p>
            <div className="mt-4">
              <KeyValue items={[
                ["Confidence", <Confidence key="c" value={result.confidence} />],
                ["Pattern", result.pattern],
                ["Evidence", result.source?.replaceAll("_", " ")],
                ["Mail domain", result.mail_domain],
                ["Provider", result.provider_class?.replaceAll("_", " ")],
                ["Reasons", result.reasons?.join(", ")],
                ["Verifier", result.verification && <StatusBadge key="v" status={result.verification.status} />],
              ]} />
            </div>
          </Card>
          <Card className="lg:col-span-3" title="How it was found">
            <StepTimeline steps={result.steps} />
          </Card>
          {result.candidates?.length > 0 && (
            <Card className="lg:col-span-5" title="Candidates checked" subtitle="Checked in rank order; the search stops at the first confirmed mailbox.">
              <CandidateTable candidates={result.candidates} />
            </Card>
          )}
        </div>
      )}
    </>
  );
}
