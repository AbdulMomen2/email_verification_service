import { useState } from "react";
import { api } from "../lib/api.js";
import { date, number, reason } from "../lib/format.js";
import {
  Badge, Button, Card, Confirm, Dialog, Empty, ErrorNote, Field, FilePicker, Input, Loading,
  Notice, PageHeader, Select, Table, useLoad, useToast,
} from "../ui/kit.jsx";

const SOURCES = {
  bouncer: "Bouncer CSV export (email, status, reason)",
  zerobounce: "ZeroBounce CSV export (Email Address, ZB Status, ZB Sub Status)",
  generic: "Generic: email,status with accepted / not_found / catch_all / unknown",
};

function ImportDialog({ open, onClose, onDone }) {
  const toast = useToast();
  const [file, setFile] = useState(null);
  const [source, setSource] = useState("bouncer");
  const [observed, setObserved] = useState("");
  const [days, setDays] = useState(30);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  function close() { setFile(null); setError(null); setResult(null); onClose(); }
  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const created = await api("/evidence", {
        method: "POST",
        csv: await file.text(),
        query: { source, filename: file.name, valid_days: days, observed_at: observed ? new Date(observed).toISOString() : undefined },
      });
      setResult(created);
      toast.success(created.duplicate_file ? "This file was already imported." : "Evidence imported.");
      onDone();
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={close} title="Import verifier results"
      description="Results become dated mailbox evidence. Nothing changes until you re-run verification."
      footer={result ? <Button variant="primary" onClick={close}>Done</Button> : <><Button onClick={close}>Cancel</Button><Button variant="primary" busy={busy} disabled={!file} onClick={submit}>Import</Button></>}>
      {result ? (
        <div className="space-y-3 text-sm">
          <Notice tone="green" title={`${number(result.counts.unique_addresses)} addresses imported`}>
            {number(result.counts.matched_contacts)} match contacts in your lists · {number(result.counts.unmatched)} do not.
            {result.counts.strong_risk_suppressed > 0 && ` ${number(result.counts.strong_risk_suppressed)} high-risk addresses were added to suppression.`}
          </Notice>
          <div className="flex flex-wrap gap-2">{Object.entries(result.counts.by_mailbox).map(([code, count]) => <Badge key={code}>{reason(code)}: {number(count)}</Badge>)}</div>
          <p className="text-slate-500">Next: open the list and re-run verification so Targets pick up this evidence.</p>
        </div>
      ) : (
        <div className="space-y-4">
          <Field label="Source" hint={SOURCES[source]}>
            {id => <Select id={id} value={source} onChange={event => setSource(event.target.value)}><option value="bouncer">Bouncer</option><option value="zerobounce">ZeroBounce</option><option value="generic">Generic CSV</option></Select>}
          </Field>
          <FilePicker file={file} onFile={setFile} />
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Checked at" hint="When the verifier ran. Defaults to now.">{id => <Input id={id} type="datetime-local" value={observed} onChange={event => setObserved(event.target.value)} />}</Field>
            <Field label="Valid for (days)" hint="Expired evidence never releases a Target.">{id => <Input id={id} type="number" min={1} max={90} value={days} onChange={event => setDays(Number(event.target.value))} />}</Field>
          </div>
          <ErrorNote error={error} />
          <p className="text-xs text-slate-500">Unknown statuses stop the import with a line number — Oikko never guesses that a mailbox exists.</p>
        </div>
      )}
    </Dialog>
  );
}

export default function Evidence() {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [remove, setRemove] = useState(null);
  const { data, error, reload } = useLoad(() => api("/evidence"), []);
  const columns = [
    { key: "file", label: "File", render: row => <><p className="font-medium">{row.filename || "Upload"}</p><p className="text-xs text-slate-500">{row.source} · {row.mapping_version}</p></> },
    { key: "checked", label: "Checked at", render: row => date(row.observed_at) },
    { key: "expires", label: "Expires", render: row => row.expired ? <Badge tone="red">Expired {date(row.expires_at)}</Badge> : date(row.expires_at) },
    { key: "count", label: "Addresses", render: row => number(row.counts.unique_addresses), cellClassName: "tabular-nums" },
    { key: "matched", label: "In your lists", render: row => number(row.counts.matched_contacts), cellClassName: "tabular-nums" },
    { key: "confirmed", label: "Confirmed", render: row => number(row.counts.by_mailbox?.MAILBOX_ACCEPTED), cellClassName: "tabular-nums" },
    { key: "actions", label: "", render: row => <Button size="sm" variant="ghost" className="text-rose-600" onClick={() => setRemove(row)}>Delete</Button> },
  ];
  return (
    <>
      <PageHeader title="Mailbox evidence" description="Results from your email verifier. Each address keeps its source, check date and expiry; the newest unexpired result is used."
        actions={<Button variant="primary" onClick={() => setOpen(true)}>Import results</Button>} />
      <div className="mb-6"><Notice tone="blue" title="Why evidence matters">
        DNS shows a domain accepts mail; only a mailbox check shows the person’s address exists. Oikko never releases a Target without fresh, confirmed evidence.
      </Notice></div>
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>
        {!data ? <Loading /> : <Table columns={columns} rows={data} rowKey={row => row.id}
          empty={<Empty title="No evidence imported" action={<Button variant="primary" onClick={() => setOpen(true)}>Import results</Button>}>Run verification, download “needs verification”, check it with your verifier, then import the results here.</Empty>} />}
      </Card>
      <ImportDialog open={open} onClose={() => setOpen(false)} onDone={reload} />
      <Confirm open={!!remove} onClose={() => setRemove(null)} title="Delete this evidence import?"
        onConfirm={async () => { await api(`/evidence/${remove.id}`, { method: "DELETE" }); toast.success("Evidence deleted. Re-run to apply."); reload(); }}>
        Future runs will not use these results. Existing runs keep what they recorded.
      </Confirm>
    </>
  );
}
