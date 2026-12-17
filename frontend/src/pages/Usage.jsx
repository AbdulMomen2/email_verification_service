import { Upload } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api.js";
import { number, percent } from "../lib/format.js";
import { setQuery } from "../lib/router.js";
import { statusMeta } from "../lib/verdict.js";
import { StatusBadge } from "../ui/evidence.jsx";
import { Button, Card, Dialog, Empty, ErrorNote, FilePicker, PageHeader, Select, Skeleton, Stat, Table, useLoad, useToast } from "../ui/kit.jsx";

const KINDS = [["verifications", "Emails verified"], ["finds_attempted", "People searched"], ["finds_valid", "Valid emails found"], ["credits", "Credits used"]];

export default function Usage({ route }) {
  const days = ["7", "30", "90", "365"].includes(route.query.days) ? route.query.days : "30";
  const { data, error, reload } = useLoad(() => api("/svc/usage", { query: { days } }), [days]);
  const byDay = new Map();
  for (const entry of data?.daily || []) byDay.set(entry.day, { ...byDay.get(entry.day), day: entry.day, [entry.kind]: entry.count });
  const rows = [...byDay.values()].reverse();
  const totals = data?.totals || {};
  return (
    <>
      <PageHeader title="Usage" actions={(
        <Select aria-label="Period" value={days} onChange={event => setQuery({ days: event.target.value })} className="w-40">
          <option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option><option value="365">Last 12 months</option>
        </Select>
      )} />
      <ErrorNote error={error} onRetry={reload} />
      {data && (
        <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
          {KINDS.map(([key, label]) => <Stat key={key} label={label} value={totals[key] || 0} hint={key === "finds_valid" && totals.finds_attempted ? `${percent(totals.finds_valid || 0, totals.finds_attempted, 0)} of searches` : undefined} />)}
        </div>
      )}
      {!data ? !error && <Skeleton rows={5} /> : (
        <Card padded={false}>
          <Table rowKey={row => row.day} rows={rows} empty={<Empty title="Nothing was checked in this period" />}
            columns={[
              { key: "day", label: "Day", render: row => new Date(`${row.day}T00:00`).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" }) },
              ...KINDS.map(([key, label]) => ({ key, label, cellClassName: "tabular-nums", render: row => number(row[key] || 0) })),
            ]} />
        </Card>
      )}
      <SendResults />
    </>
  );
}

// How many of our answers held when the client really wrote to people.
function SendResults() {
  const { data, error, reload } = useLoad(() => api("/svc/outcomes"), []);
  const [adding, setAdding] = useState(false);
  return (
    <div className="mt-5">
      <Card padded={false} title="Bounces in your own sends" subtitle="Upload the report of your sending tool to see how many addresses bounced."
        actions={<Button size="sm" icon={Upload} onClick={() => setAdding(true)}>Upload report</Button>}>
        {error && <div className="p-4"><ErrorNote error={error} onRetry={reload} /></div>}
        {!data ? !error && <Skeleton rows={2} /> : (
          <Table rowKey={row => row.name} rows={data.answers} empty={<Empty title="No report uploaded yet" />}
            columns={[
              { key: "name", label: "Our answer", render: row => <StatusBadge status={row.name} title={statusMeta(row.name).help} /> },
              { key: "sent", label: "Sent", cellClassName: "tabular-nums", render: row => number(row.sent) },
              { key: "bounced", label: "Bounced", cellClassName: "tabular-nums", render: row => number(row.bounced) },
              { key: "rate", label: "Bounce rate", cellClassName: "tabular-nums", render: row => <span title={`At most ${percent(row.at_most, 1)} with 95% certainty`}>{percent(row.bounced, row.sent)}</span> },
            ]} />
        )}
      </Card>
      {adding && <ReportDialog onClose={() => setAdding(false)} onDone={reload} />}
    </div>
  );
}

function ReportDialog({ onClose, onDone }) {
  const toast = useToast();
  const [file, setFile] = useState(null);
  const [onlyBounces, setOnlyBounces] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function submit(event) {
    event.preventDefault();
    if (!file) return setError(new Error("Choose a file"));
    setBusy(true);
    setError(null);
    try {
      const done = await api("/svc/outcomes", { method: "POST", raw: await file.arrayBuffer(), query: { filename: file.name, all_bounced: onlyBounces || undefined } });
      toast.success([`${number(done.addresses)} ${done.addresses === 1 ? "address" : "addresses"} read`, `${number(done.bounced)} bounced`, done.blocked && `${number(done.blocked)} blocked because they unsubscribed or complained`, done.matched < done.addresses && `${number(done.addresses - done.matched)} not checked here before`].filter(Boolean).join(", "));
      onDone();
      onClose();
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
    return undefined;
  }
  return (
    <Dialog open onClose={onClose} title="Upload report" footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="report-form" variant="primary" busy={busy}>Upload</Button></>}>
      <form id="report-form" onSubmit={submit} noValidate className="space-y-4">
        <FilePicker file={file} accept=".csv,.tsv,.txt,.xlsx,.json" onFile={chosen => { setFile(chosen); setError(null); }} hint={onlyBounces ? "Needs an email column" : "Needs an email column and an event column, such as delivered or bounced"} />
        <label className="flex cursor-pointer items-start gap-2.5 text-[13px]">
          <input type="checkbox" className="mt-0.5 size-4 accent-brand-600" checked={onlyBounces} onChange={event => { setOnlyBounces(event.target.checked); setError(null); }} />
          <span>This file only lists bounced addresses<span className="block text-muted">They become invalid here, but no bounce rate can be shown.</span></span>
        </label>
        <p className="text-[13px] text-muted">People who unsubscribed or complained are added to your blocked list.</p>
        <ErrorNote error={error} />
      </form>
    </Dialog>
  );
}
