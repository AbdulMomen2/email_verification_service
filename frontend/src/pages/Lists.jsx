import { useState } from "react";
import { api } from "../lib/api.js";
import { countLines, guessEmailColumn, parseCsvPreview } from "../lib/csv.js";
import { ago, number } from "../lib/format.js";
import { go } from "../lib/router.js";
import { RunBadge } from "../ui/domain.jsx";
import {
  Button, Card, Dialog, Empty, ErrorNote, Field, FilePicker, Input, Loading, PageHeader, Select,
  Table, Textarea, useLoad, useToast,
} from "../ui/kit.jsx";

const MAX_BYTES = 128 * 1024 * 1024;

export function UploadListDialog({ open, onClose }) {
  const toast = useToast();
  const [file, setFile] = useState(null);
  const [text, setText] = useState("");
  const [preview, setPreview] = useState(null);
  const [form, setForm] = useState({ name: "", description: "", email_column: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function choose(chosen) {
    setError(null);
    if (chosen.size > MAX_BYTES) {
      setError(new Error("Files are limited to 128 MB."));
      return;
    }
    const content = await chosen.text();
    const parsed = parseCsvPreview(content);
    setFile(chosen);
    setText(content);
    setPreview({ ...parsed, lines: Math.max(0, countLines(content) - 1) });
    setForm(current => ({
      ...current,
      name: current.name || chosen.name.replace(/\.csv$/i, ""),
      email_column: guessEmailColumn(parsed.header, parsed.rows),
    }));
  }

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const created = await api("/lists", {
        method: "POST",
        csv: text,
        query: { name: form.name, email_column: form.email_column, filename: file.name, description: form.description },
      });
      toast.success(`Imported ${number(created.contacts)} contacts into “${created.name}”.`);
      reset();
      go(`#/lists/${created.id}`);
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  function reset() {
    setFile(null); setText(""); setPreview(null); setError(null);
    setForm({ name: "", description: "", email_column: "" });
    onClose();
  }

  const index = preview?.header.indexOf(form.email_column) ?? -1;
  return (
    <Dialog open={open} onClose={reset} wide title="Upload a contact list"
      description="Every column is kept with each contact. Duplicates and invalid rows are kept too, so the list always matches your file."
      footer={<><Button onClick={reset}>Cancel</Button><Button variant="primary" type="submit" form="upload-list" busy={busy} disabled={!file || !form.email_column}>Import {preview ? number(preview.lines) : ""} rows</Button></>}>
      <form id="upload-list" onSubmit={submit} className="space-y-4">
        <FilePicker file={file} onFile={choose} hint="UTF-8 CSV with a header row, up to 250,000 rows" />
        {preview && (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="List name">{id => <Input id={id} required maxLength={160} value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} />}</Field>
              <Field label="Email column" hint={index >= 0 ? `Example: ${preview.rows[0]?.[index] || "—"}` : "Choose the column that holds email addresses."}>
                {id => (
                  <Select id={id} required value={form.email_column} onChange={event => setForm({ ...form, email_column: event.target.value })}>
                    <option value="">Choose a column</option>
                    {preview.header.map(name => <option key={name} value={name}>{name}</option>)}
                  </Select>
                )}
              </Field>
            </div>
            <Field label="Description (optional)">{id => <Textarea id={id} rows={2} value={form.description} onChange={event => setForm({ ...form, description: event.target.value })} placeholder="Where this list came from and how it may be used" />}</Field>
            <div className="overflow-x-auto rounded-xl ring-1 ring-slate-200 dark:ring-slate-800">
              <table className="min-w-full text-xs">
                <thead className="bg-slate-50 dark:bg-slate-950/40"><tr>{preview.header.map(name => <th key={name} className={`whitespace-nowrap px-3 py-2 text-left font-semibold ${name === form.email_column ? "text-brand-700 dark:text-brand-300" : "text-slate-500"}`}>{name}</th>)}</tr></thead>
                <tbody>{preview.rows.map((row, rowIndex) => <tr key={rowIndex} className="border-t border-slate-100 dark:border-slate-800">{preview.header.map((name, column) => <td key={name} className="max-w-48 truncate whitespace-nowrap px-3 py-1.5">{row[column]}</td>)}</tr>)}</tbody>
              </table>
            </div>
          </>
        )}
        <ErrorNote error={error} />
      </form>
    </Dialog>
  );
}

export default function Lists() {
  const [upload, setUpload] = useState(false);
  const { data, error, reload } = useLoad(() => api("/lists"), [], {
    poll: lists => lists?.some(list => ["QUEUED", "PROCESSING"].includes(list.latest_run_state)),
  });
  const columns = [
    { key: "name", label: "List", render: list => <><a href={`#/lists/${list.id}`} className="font-medium text-slate-900 hover:text-brand-700 dark:text-white">{list.name}</a><p className="text-xs text-slate-500">{list.source_filename || "Added manually"}</p></> },
    { key: "contacts", label: "Contacts", render: list => number(list.contacts), cellClassName: "tabular-nums" },
    { key: "run", label: "Latest verification", render: list => list.latest_run_id
      ? <a href={`#/runs/${list.latest_run_id}`} className="inline-flex items-center gap-2"><RunBadge state={list.latest_run_state} /><span className="text-xs text-slate-500">{list.latest_run_profile} · {ago(list.latest_run_at)}</span></a>
      : <span className="text-xs text-slate-500">Not verified yet</span> },
    { key: "targets", label: "Targets", render: list => list.latest_run_counts ? number(list.latest_run_counts.targets) : "—", cellClassName: "tabular-nums" },
    { key: "updated", label: "Updated", render: list => <span className="text-xs text-slate-500">{ago(list.updated_at)}</span> },
  ];
  return (
    <>
      <PageHeader title="Contact lists" description="Prospect files with every original column. Edit contacts, run verification and attach lists to campaigns."
        actions={<Button variant="primary" onClick={() => setUpload(true)}>Upload list</Button>} />
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>
        {!data ? <Loading /> : (
          <Table columns={columns} rows={data} rowKey={list => list.id} onRowClick={list => go(`#/lists/${list.id}`)}
            empty={<Empty title="No lists yet" action={<Button variant="primary" onClick={() => setUpload(true)}>Upload your first list</Button>}>Upload a CSV of prospects. Oikko keeps company, website and location columns for your campaign file.</Empty>} />
        )}
      </Card>
      <UploadListDialog open={upload} onClose={() => setUpload(false)} />
    </>
  );
}
