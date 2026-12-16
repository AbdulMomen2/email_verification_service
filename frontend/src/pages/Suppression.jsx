import { useEffect, useState } from "react";
import { api, download } from "../lib/api.js";
import { date, number } from "../lib/format.js";
import {
  Badge, Button, Card, Confirm, Dialog, Empty, ErrorNote, Field, FilePicker, Input, Loading,
  PageHeader, Pagination, Select, Table, useLoad, useToast,
} from "../ui/kit.jsx";

function AddDialog({ open, onClose, onDone }) {
  const toast = useToast();
  const [mode, setMode] = useState("single");
  const [form, setForm] = useState({ scope: "EMAIL", value: "", reason: "" });
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  function close() { setForm({ scope: "EMAIL", value: "", reason: "" }); setFile(null); setError(null); onClose(); }
  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = mode === "single"
        ? await api("/suppressions", { method: "POST", body: form })
        : await api("/suppressions/import", { method: "POST", csv: await file.text() });
      toast.success(`${number(result.added)} added · ${number(result.already_present)} already present${result.invalid ? ` · ${number(result.invalid)} invalid` : ""}.`);
      onDone();
      close();
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={close} title="Add to suppression"
      description="Suppressed addresses and domains are excluded from every run and re-checked at every release."
      footer={<><Button onClick={close}>Cancel</Button><Button type="submit" form="suppress-form" variant="primary" busy={busy} disabled={mode === "file" && !file}>Add</Button></>}>
      <form id="suppress-form" onSubmit={submit} className="space-y-4">
        <div className="flex gap-2">
          <Button size="sm" variant={mode === "single" ? "primary" : "secondary"} onClick={() => setMode("single")}>One entry</Button>
          <Button size="sm" variant={mode === "file" ? "primary" : "secondary"} onClick={() => setMode("file")}>Import CSV</Button>
        </div>
        {mode === "single" ? (
          <>
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Type">{id => <Select id={id} value={form.scope} onChange={event => setForm({ ...form, scope: event.target.value })}><option value="EMAIL">Email</option><option value="DOMAIN">Domain</option></Select>}</Field>
              <Field label={form.scope === "EMAIL" ? "Email address" : "Domain"} className="sm:col-span-2">
                {id => <Input id={id} required value={form.value} placeholder={form.scope === "EMAIL" ? "name@company.com" : "company.com"} onChange={event => setForm({ ...form, value: event.target.value })} />}
              </Field>
            </div>
            <Field label="Reason (optional)">{id => <Input id={id} value={form.reason} placeholder="Unsubscribed, asked not to be contacted…" onChange={event => setForm({ ...form, reason: event.target.value })} />}</Field>
          </>
        ) : (
          <FilePicker file={file} onFile={setFile} hint="Columns: scope,value[,reason] — or a single email or domain column" />
        )}
        <ErrorNote error={error} />
      </form>
    </Dialog>
  );
}

function ReasonDialog({ entry, onClose, onDone }) {
  const toast = useToast();
  const [value, setValue] = useState("");
  useEffect(() => { if (entry) setValue(entry.reason); }, [entry]);
  async function save(event) {
    event.preventDefault();
    try {
      await api(`/suppressions/${entry.id}`, { method: "PATCH", body: { reason: value } });
      toast.success("Reason updated.");
      onDone();
      onClose();
    } catch (error) {
      toast.error(error.message);
    }
  }
  return (
    <Dialog open={!!entry} onClose={onClose} title={entry ? `Edit ${entry.value}` : ""}
      footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="reason-form" variant="primary">Save</Button></>}>
      <form id="reason-form" onSubmit={save}><Field label="Reason">{id => <Input id={id} value={value} onChange={event => setValue(event.target.value)} />}</Field></form>
    </Dialog>
  );
}

export default function Suppression() {
  const toast = useToast();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState({ q: "", scope: "" });
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(new Set());
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(null);
  const [confirm, setConfirm] = useState(false);
  const size = 50;
  const { data, error, reload } = useLoad(() => api("/suppressions", { query: { ...query, page, size } }), [query, page]);
  useEffect(() => {
    const timer = setTimeout(() => { setQuery(current => ({ ...current, q: search })); setPage(1); }, 300);
    return () => clearTimeout(timer);
  }, [search]);
  const columns = [
    { key: "value", label: "Entry", render: row => <span className="font-medium">{row.value}</span> },
    { key: "scope", label: "Type", render: row => <Badge tone={row.scope === "DOMAIN" ? "violet" : "slate"}>{row.scope === "DOMAIN" ? "Domain" : "Email"}</Badge> },
    { key: "reason", label: "Reason", render: row => row.reason || <span className="text-slate-400">—</span> },
    { key: "source", label: "Source", render: row => <span className="text-xs text-slate-500">{row.source}</span> },
    { key: "added", label: "Added", render: row => <span className="text-xs text-slate-500">{date(row.created_at)}</span> },
    { key: "edit", label: "", render: row => <Button size="sm" variant="ghost" onClick={event => { event.stopPropagation(); setEditing(row); }}>Edit</Button> },
  ];
  return (
    <>
      <PageHeader title="Suppression" description="People and domains you must never email. Checked when runs start and again whenever a wave is released."
        actions={<>
          <Button onClick={() => download("/suppressions/export", "suppression.csv").catch(failure => toast.error(failure.message))}>Export</Button>
          <Button variant="primary" onClick={() => setAdding(true)}>Add entries</Button>
        </>} />
      {data?.by_source?.length > 0 && (
        <div className="mb-4 flex flex-wrap gap-2">{data.by_source.map(item => <Badge key={item.source}>{item.source}: {number(item.n)}</Badge>)}</div>
      )}
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 p-4 dark:border-slate-800">
          <Input type="search" placeholder="Search entries or reasons…" value={search} onChange={event => setSearch(event.target.value)} className="w-full max-w-xs" aria-label="Search suppression" />
          <Select value={query.scope} onChange={event => { setQuery({ ...query, scope: event.target.value }); setPage(1); }} className="w-auto" aria-label="Filter by type">
            <option value="">Emails and domains</option><option value="EMAIL">Emails</option><option value="DOMAIN">Domains</option>
          </Select>
          {selected.size > 0 && <Button size="sm" variant="danger" className="ml-auto" onClick={() => setConfirm(true)}>Remove {selected.size}</Button>}
        </div>
        {!data ? <Loading /> : (
          <>
            <Table columns={columns} rows={data.rows} rowKey={row => row.id} selectable selected={selected} onSelect={setSelected}
              empty={<Empty title="Nothing suppressed yet" mood="sleepy" action={<Button variant="primary" onClick={() => setAdding(true)}>Add entries</Button>}>Import past unsubscribes, bounces and do-not-contact requests before your first send.</Empty>} />
            <Pagination page={page} size={size} total={data.total} onPage={setPage} />
          </>
        )}
      </Card>
      <AddDialog open={adding} onClose={() => setAdding(false)} onDone={reload} />
      <ReasonDialog entry={editing} onClose={() => setEditing(null)} onDone={reload} />
      <Confirm open={confirm} onClose={() => setConfirm(false)} title={`Remove ${selected.size} entries?`} confirmLabel="Remove"
        onConfirm={async () => { const result = await api("/suppressions/delete", { method: "POST", body: { ids: [...selected] } }); toast.success(`Removed ${result.deleted}.`); setSelected(new Set()); reload(); }}>
        These addresses could be released again in future waves. Only remove entries added by mistake.
      </Confirm>
    </>
  );
}
