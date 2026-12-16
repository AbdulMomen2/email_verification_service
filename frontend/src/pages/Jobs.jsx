import { useState } from "react";
import { api } from "../lib/api.js";
import { ago, number } from "../lib/format.js";
import { go } from "../lib/router.js";
import { FIELDS, MODES, modesFor } from "../lib/verdict.js";
import { Badge, Button, Card, Empty, ErrorNote, FilePicker, Loading, PageHeader, Progress, Select, Table, Textarea, useLoad, useToast } from "../ui/kit.jsx";

const ACTIVE = ["queued", "running", "retry_wait"];
const JOB_TONE = { queued: "slate", running: "blue", retry_wait: "amber", completed: "green", failed: "red", cancelled: "slate" };
const JOB_LABEL = { queued: "Queued", running: "Running", retry_wait: "Waiting to retry", completed: "Completed", failed: "Failed", cancelled: "Cancelled" };

export const JobBadge = ({ status }) => <Badge tone={JOB_TONE[status]}>{JOB_LABEL[status] || status}</Badge>;

export default function Jobs() {
  const { data, error, reload } = useLoad(() => api("/svc/list-jobs"), [], {
    poll: jobs => jobs?.some(job => ACTIVE.includes(job.status)),
  });
  const [creating, setCreating] = useState(false);
  return (
    <>
      <PageHeader title="Lists & jobs"
        description="Upload any list (CSV, TSV, Excel, JSON or pasted). Oikko detects the columns, then verifies emails, finds missing ones, or both."
        actions={!creating && <Button variant="primary" onClick={() => setCreating(true)}>New list job</Button>} />
      {creating && <NewJob onCancel={() => setCreating(false)} />}
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false} className="mt-4">
        {!data ? <Loading /> : (
          <Table rowKey={job => job.id} rows={data} onRowClick={job => go(`#/jobs/${job.id}`)}
            empty={<Empty title="No list jobs yet">Upload a list to verify or find emails in bulk.</Empty>}
            columns={[
              { key: "name", label: "List", render: job => <span className="font-medium">{job.name || job.filename}</span> },
              { key: "job_type", label: "Mode", render: job => MODES[job.job_type]?.label || job.job_type },
              { key: "status", label: "Status", render: job => <JobBadge status={job.status} /> },
              { key: "progress", label: "Progress", render: job => (
                <div className="w-40"><Progress value={job.processed} max={job.total} /><span className="text-xs text-slate-500">{number(job.processed)} / {number(job.total)}</span></div>
              ) },
              { key: "created_at", label: "Created", render: job => ago(job.created_at) },
            ]} />
        )}
      </Card>
    </>
  );
}

function NewJob({ onCancel }) {
  const toast = useToast();
  const [file, setFile] = useState(null);
  const [paste, setPaste] = useState("");
  const [imported, setImported] = useState(null);
  const [fields, setFields] = useState({});
  const [mode, setMode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function upload() {
    setBusy(true);
    setError(null);
    try {
      const body = file ? await file.arrayBuffer() : new TextEncoder().encode(paste);
      const result = await api("/svc/imports", { method: "POST", raw: body, query: { filename: file?.name || "pasted.csv" } });
      setImported(result);
      const chosen = Object.fromEntries(Object.entries(result.mapping.fields).map(([key, value]) => [key, value ? value.index : null]));
      setFields(chosen);
      setMode(modesFor(chosen).modes.at(-1) || "");
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const job = await api("/svc/list-jobs", { method: "POST", body: { import_id: imported.import_id, job_type: mode, mapping: fields } });
      toast.success("List job started");
      go(`#/jobs/${job.id}`);
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
  }

  const { modes, nameOnlyCompany } = modesFor(fields);
  const mappedIndex = new Map(Object.entries(fields).filter(([, value]) => value !== null).map(([key, value]) => [value, key]));

  return (
    <Card title={imported ? "2. Check the columns" : "1. Add your list"} className="mb-4"
      subtitle={imported ? `${number(imported.rows)} rows · ${imported.format.toUpperCase()}${imported.has_header ? "" : " · no header row detected"}` : "Any layout and any column names."}
      actions={<Button size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>}>
      <ErrorNote error={error} />
      {!imported ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <FilePicker accept=".csv,.tsv,.txt,.xlsx,.json,text/csv" file={file} onFile={setFile} hint="CSV, TSV, Excel (.xlsx) or JSON" />
          <div>
            <Textarea rows={6} value={paste} onChange={event => setPaste(event.target.value)} disabled={Boolean(file)}
              placeholder={"…or paste rows here, e.g.\nJane Doe, acme.com\njohn@beta.io"} />
          </div>
          <div className="lg:col-span-2"><Button variant="primary" busy={busy} disabled={!file && !paste.trim()} onClick={upload}>Upload and detect columns</Button></div>
        </div>
      ) : (
        <>
          {imported.warnings?.map(warning => <p key={warning} className="mb-2 text-xs text-amber-600">{warning}</p>)}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {FIELDS.map(([key, label]) => (
              <label key={key} className="text-sm">
                <span className="flex items-center justify-between text-xs font-medium text-slate-500">
                  {label}
                  {imported.mapping.confidence[key] !== undefined && fields[key] === imported.mapping.fields[key]?.index &&
                    <Badge tone={imported.mapping.confidence[key] > 0.75 ? "green" : "amber"}>auto {Math.round(imported.mapping.confidence[key] * 100)}%</Badge>}
                </span>
                <Select value={fields[key] ?? ""} onChange={event => setFields(current => ({ ...current, [key]: event.target.value === "" ? null : Number(event.target.value) }))}>
                  <option value="">— not in this list —</option>
                  {imported.columns.map((column, index) => <option key={column} value={index}>{column}</option>)}
                </Select>
              </label>
            ))}
          </div>
          <div className="mt-4 overflow-x-auto rounded-xl ring-1 ring-slate-200 dark:ring-slate-800">
            <table className="min-w-full text-xs">
              <thead className="bg-slate-50 dark:bg-slate-950/40">
                <tr>{imported.columns.map((column, index) => (
                  <th key={column} className="whitespace-nowrap px-3 py-2 text-left font-semibold text-slate-600 dark:text-slate-300">
                    {column}{mappedIndex.has(index) && <Badge tone="violet" className="ml-1">{FIELDS.find(([k]) => k === mappedIndex.get(index))[1]}</Badge>}
                  </th>
                ))}</tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {imported.preview.slice(0, 8).map((row, rowIndex) => (
                  <tr key={rowIndex}>{row.map((cell, index) => (
                    <td key={index} className={`max-w-56 truncate px-3 py-1.5 ${mappedIndex.has(index) ? "bg-brand-50/50 dark:bg-brand-500/10" : ""}`}>{cell}</td>
                  ))}</tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3 className="mt-5 text-sm font-semibold">3. What should Oikko do?</h3>
          {!modes.length && <p className="mt-1 text-sm text-rose-600">Map an email column to verify, or a person's name plus a company domain, website, work email or company name to find emails. The finder needs a person; company-only lists can't be searched yet.</p>}
          <div className="mt-2 grid gap-2 sm:grid-cols-3">
            {modes.map(key => (
              <button key={key} type="button" onClick={() => setMode(key)}
                className={`rounded-xl p-3 text-left ring-1 transition ${mode === key ? "bg-brand-50 ring-brand-400 dark:bg-brand-500/10" : "ring-slate-200 hover:ring-slate-300 dark:ring-slate-700"}`}>
                <p className="text-sm font-medium">{MODES[key].label}</p>
                <p className="text-xs text-slate-500">{MODES[key].help}</p>
              </button>
            ))}
          </div>
          {nameOnlyCompany && <p className="mt-2 text-xs text-amber-600">Only a company name is mapped: domains will be guessed and confirmed from company websites, which finds fewer people than a domain or website column.</p>}
          <div className="mt-4 flex gap-2">
            <Button variant="primary" busy={busy} disabled={!mode || !modes.includes(mode)} onClick={start}>Start {MODES[mode]?.label.toLowerCase() || "job"}</Button>
            <Button onClick={() => setImported(null)}>Upload a different list</Button>
          </div>
        </>
      )}
    </Card>
  );
}
