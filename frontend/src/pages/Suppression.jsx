import { Download, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api, download } from "../lib/api.js";
import { date, number } from "../lib/format.js";
import { Button, Card, Confirm, cx, Dialog, Empty, ErrorNote, Field, FilePicker, Input, PageHeader, Pagination, SearchBox, Select, Skeleton, Table, useLoad, useToast } from "../ui/kit.jsx";

const SIZE = 50;
const SOURCE = { manual: "Added by hand", import: "CSV import" };
const sourceName = value => SOURCE[value] || (value || "").replaceAll("_", " ").replace(/^./, c => c.toUpperCase());

function AddDialog({ onClose, onDone }) {
  const toast = useToast();
  const [mode, setMode] = useState("single");
  const [form, setForm] = useState({ value: "", reason: "" });
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [error, setError] = useState(null);

  async function submit(event) {
    event.preventDefault();
    const value = form.value.trim().replace(/^@/, "");
    if (mode === "single" && !value) return setProblem("Enter an email address or a domain");
    if (mode === "file" && !file) return setError(new Error("Choose a CSV file"));
    setBusy(true);
    setError(null);
    try {
      const result = mode === "single"
        ? await api("/suppressions", { method: "POST", body: { scope: value.includes("@") ? "EMAIL" : "DOMAIN", value, reason: form.reason.trim() } })
        : await api("/suppressions/import", { method: "POST", csv: await file.text() });
      const parts = [`${number(result.added)} blocked`, result.already_present && `${number(result.already_present)} already blocked`, result.invalid && `${number(result.invalid)} not valid and skipped`];
      toast.success(parts.filter(Boolean).join(", "));
      onDone();
      onClose();
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
    return undefined;
  }
  return (
    <Dialog open onClose={onClose} title="Block addresses"
      footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="block-form" variant="primary" busy={busy}>{mode === "single" ? "Block" : "Import file"}</Button></>}>
      <form id="block-form" onSubmit={submit} noValidate className="space-y-4">
        <div role="group" aria-label="How to add" className="inline-flex rounded-lg bg-raised p-0.5">
          {[["single", "One entry"], ["file", "CSV file"]].map(([key, label]) => (
            <button key={key} type="button" aria-pressed={mode === key} onClick={() => { setMode(key); setError(null); }}
              className={cx("h-8 rounded-md px-3 text-[13px] font-medium", mode === key ? "bg-canvas text-ink" : "text-muted hover:text-ink")}>{label}</button>
          ))}
        </div>
        {mode === "single" ? (
          <>
            <Field label="Email address or domain" hint="A domain blocks every address on it" error={problem}>
              {id => <Input id={id} autoComplete="off" spellCheck={false} maxLength={320} aria-invalid={Boolean(problem)} value={form.value} placeholder="name@company.com or company.com…" onChange={event => { setForm({ ...form, value: event.target.value }); setProblem(""); }} />}
            </Field>
            <Field label="Reason (optional)">{id => <Input id={id} autoComplete="off" maxLength={200} value={form.reason} onChange={event => setForm({ ...form, reason: event.target.value })} />}</Field>
          </>
        ) : <FilePicker file={file} onFile={chosen => { setFile(chosen); setError(null); }} hint="One column named email or domain, or the columns scope, value and reason" />}
        <ErrorNote error={error} />
      </form>
    </Dialog>
  );
}

function ReasonDialog({ entry, onClose, onDone }) {
  const [value, setValue] = useState(entry.reason || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function save(event) {
    event.preventDefault();
    setBusy(true);
    try {
      await api(`/suppressions/${entry.id}`, { method: "PATCH", body: { reason: value.trim() } });
      onDone();
      onClose();
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
  }
  return (
    <Dialog open onClose={onClose} title={`Reason for ${entry.value}`} footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="reason-form" variant="primary" busy={busy}>Save reason</Button></>}>
      <form id="reason-form" onSubmit={save} className="space-y-3"><Field label="Reason">{id => <Input id={id} autoComplete="off" maxLength={200} value={value} onChange={event => setValue(event.target.value)} />}</Field><ErrorNote error={error} /></form>
    </Dialog>
  );
}

export default function Suppression() {
  const toast = useToast();
  const [filter, setFilter] = useState({ q: "", scope: "", page: 1 });
  const [selected, setSelected] = useState(new Set());
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const { data, error, reload } = useLoad(() => api("/suppressions", { query: { ...filter, size: SIZE } }), [filter]);
  useEffect(() => { setSelected(new Set()); }, [filter]);
  const filtered = Boolean(filter.q || filter.scope);

  async function save() {
    setBusy(true);
    try { await download("/suppressions/export", "oikko-blocked.csv"); } catch (failure) { toast.error(failure.message); } finally { setBusy(false); }
  }
  async function unblock() {
    const result = await api("/suppressions/delete", { method: "POST", body: { ids: [...selected] } });
    toast.success(`${number(result.deleted)} unblocked`);
    setSelected(new Set());
    if (data.rows.length === selected.size && filter.page > 1) setFilter({ ...filter, page: filter.page - 1 });
    else reload();
  }
  const columns = [
    { key: "value", label: "Address or domain", render: row => <span className="break-all font-medium">{row.value}</span> },
    { key: "scope", label: "Type", render: row => (row.scope === "DOMAIN" ? "Domain" : "Email") },
    { key: "reason", label: "Reason", render: row => row.reason || <span className="text-muted">—</span> },
    { key: "source", label: "Added from", render: row => <span className="text-muted">{sourceName(row.source)}</span> },
    { key: "added", label: "Added", render: row => <span className="whitespace-nowrap text-muted">{date(row.created_at)}</span> },
    { key: "edit", label: <span className="sr-only">Actions</span>, render: row => <Button size="sm" variant="ghost" aria-label={`Edit the reason for ${row.value}`} onClick={() => setEditing(row)}>Edit reason</Button> },
  ];
  return (
    <>
      <PageHeader title="Blocked" description="These addresses and domains are never checked, found or exported in this workspace."
        actions={<><Button icon={Download} busy={busy} disabled={!data?.total && !filtered} onClick={save}>Export</Button><Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>Block addresses</Button></>} />
      {error && <div className="mb-4"><ErrorNote error={error} onRetry={reload} /></div>}
      <Card padded={false}>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
          <SearchBox label="Search blocked" value={filter.q} onChange={q => setFilter({ ...filter, q, page: 1 })} className="w-56" />
          <Select value={filter.scope} onChange={event => setFilter({ ...filter, scope: event.target.value, page: 1 })} className="h-8 w-auto text-[13px]" aria-label="Type">
            <option value="">Emails and domains</option><option value="EMAIL">Emails</option><option value="DOMAIN">Domains</option>
          </Select>
          {selected.size > 0 && <Button size="sm" className="ml-auto" onClick={() => setConfirm(true)}>Unblock {number(selected.size)}</Button>}
        </div>
        {!data ? !error && <Skeleton rows={5} /> : (
          <>
            <Table columns={columns} rows={data.rows} rowKey={row => row.id} selectable selected={selected} onSelect={setSelected}
              empty={filtered ? <Empty title="No entries match" /> : <Empty title="Nothing is blocked" />} />
            <Pagination page={filter.page} size={SIZE} total={data.total} onPage={page => setFilter({ ...filter, page })} />
          </>
        )}
      </Card>
      {adding && <AddDialog onClose={() => setAdding(false)} onDone={reload} />}
      {editing && <ReasonDialog entry={editing} onClose={() => setEditing(null)} onDone={reload} />}
      <Confirm open={confirm} onClose={() => setConfirm(false)} onConfirm={unblock} confirmLabel="Unblock" danger={false} title={selected.size === 1 ? "Unblock this entry?" : `Unblock ${number(selected.size)} entries?`}>
        <p>They can be checked, found and exported again.</p>
      </Confirm>
    </>
  );
}
