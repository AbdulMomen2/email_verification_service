import { ClipboardPaste, FileSpreadsheet, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api.js";
import { number } from "../lib/format.js";
import { takeHandOff } from "../lib/handoff.js";
import { go } from "../lib/router.js";
import { FIELDS, MODES, modesFor } from "../lib/verdict.js";
import { Button, cx, ErrorNote, Field, Input, LinkButton, Select, Spinner, Textarea, useToast } from "../ui/kit.jsx";
import { LIST_STARTED } from "../ui/listActions.jsx";

const MAX_BYTES = 64 * 1024 * 1024;
const TYPES = /\.(csv|tsv|txt|xlsx|json)$/i;

export default function NewList({ onCreated, canCancel }) {
  const toast = useToast();
  const [paste, setPaste] = useState("");
  const [typing, setTyping] = useState(false);
  const [over, setOver] = useState(false);
  const input = useRef(null);
  const [imported, setImported] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function upload(content, filename, name) {
    setBusy(true);
    setError(null);
    try {
      const result = await api("/svc/imports", { method: "POST", raw: content, query: { filename } });
      if (!result.rows) throw new Error("This list has no rows below its header.");
      setImported({ ...result, name: name || filename.replace(/\.\w+$/, "") });
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }
  async function choose(chosen) {
    setError(null);
    if (!TYPES.test(chosen.name)) return setError(new Error("Choose a CSV, TSV, TXT, XLSX or JSON file. Save older .xls files as .xlsx first."));
    if (!chosen.size) return setError(new Error("This file is empty."));
    if (chosen.size > MAX_BYTES) return setError(new Error("This file is larger than 64 MB. Split it and upload the parts."));
    try {
      return await upload(await chosen.arrayBuffer(), chosen.name);
    } catch {
      return setError(new Error("The browser could not read this file. Check that it still exists, then choose it again."));
    }
  }
  useEffect(() => {
    const held = takeHandOff();
    if (!held) return;
    setPaste(held.text);
    upload(new TextEncoder().encode(held.text), "pasted.csv", held.name);
    // Runs once, for rows sent over from the Verify page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fromText = useCallback((text, name = "Pasted list") => {
    setPaste(text);
    upload(new TextEncoder().encode(text), "pasted.csv", name);
  }, []);
  // Ctrl+V anywhere on this page, unless the user is typing in a field.
  useEffect(() => {
    if (imported || busy) return undefined;
    const pasted = event => {
      if (event.target.closest?.("input, textarea, dialog")) return;
      const [first] = event.clipboardData.files;
      const text = event.clipboardData.getData("text");
      if (!first && !text.trim()) return;
      event.preventDefault();
      if (first) choose(first); else fromText(text);
    };
    document.addEventListener("paste", pasted);
    return () => document.removeEventListener("paste", pasted);
  }, [imported, busy, fromText]);
  async function pasteNow() {
    try {
      const text = await navigator.clipboard.readText();
      if (text.trim()) fromText(text); else setError(new Error("The clipboard has no text. Copy your rows first."));
    } catch {
      setTyping(true); // the browser does not allow reading the clipboard: paste into the box
    }
  }

  if (imported) {
    return <MapColumns imported={imported} onBack={() => { setImported(null); setError(null); }} onStarted={job => { toast.success("List started"); onCreated(); window.dispatchEvent(new Event(LIST_STARTED)); go(`#/jobs/${job.id}`); }} />;
  }
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-2xl space-y-4 px-4 py-8 lg:px-8">
        <div className="flex items-center justify-between gap-3"><h2 className="text-lg font-semibold">New list</h2>{canCancel && <LinkButton size="sm" variant="ghost" href="#/jobs">Cancel</LinkButton>}</div>
        <div onDragOver={event => { event.preventDefault(); setOver(true); }} onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOver(false); }}
          onDrop={event => { event.preventDefault(); setOver(false); const [dropped] = event.dataTransfer.files; const text = event.dataTransfer.getData("text"); if (dropped) choose(dropped); else if (text.trim()) fromText(text); }}
          className={cx("rounded-xl border border-dashed px-5 py-8 text-center transition-colors", over ? "border-brand-400 bg-brand-600/10" : "border-slate-400/60")}>
          {busy ? <div role="status" className="flex items-center justify-center gap-2.5 py-8 text-sm"><Spinner />Reading your list…</div> : (
            <>
              <Upload className="mx-auto size-6 text-muted" aria-hidden="true" />
              <p className="mt-3 text-sm font-medium">Drop a file or paste rows</p>
              <p className="mt-1 text-[13px] text-muted">CSV, TSV, Excel (.xlsx) or JSON, up to 64&nbsp;MB</p>
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                <Button variant="primary" icon={FileSpreadsheet} onClick={() => input.current.click()}>Choose file</Button>
                <Button icon={ClipboardPaste} onClick={pasteNow}>Paste</Button>
                {!typing && <Button variant="ghost" onClick={() => setTyping(true)}>Type rows</Button>}
              </div>
              <input ref={input} type="file" aria-label="Choose a list file" accept=".csv,.tsv,.txt,.xlsx,.json" className="sr-only" tabIndex={-1} onChange={event => { const [chosen] = event.target.files; event.target.value = ""; if (chosen) choose(chosen); }} />
            </>
          )}
          {typing && !busy && (
            <form className="mt-5 space-y-3 text-left" onSubmit={event => { event.preventDefault(); if (paste.trim()) fromText(paste); else setError(new Error("Enter at least one row")); }}>
              <Field label="Rows" hint="Emails, or names with a company, one per line">
                {id => <Textarea id={id} name="rows" rows={6} autoFocus autoComplete="off" spellCheck={false} value={paste} onChange={event => setPaste(event.target.value)} placeholder="Jane Doe, acme.com…" />}
              </Field>
              <Button type="submit">Continue</Button>
            </form>
          )}
        </div>
        <ErrorNote error={error} />
      </div>
    </div>
  );
}

function MapColumns({ imported, onBack, onStarted }) {
  const [fields, setFields] = useState(() => Object.fromEntries(Object.entries(imported.mapping.fields).map(([key, value]) => [key, value ? value.index : null])));
  const { modes, nameOnlyCompany } = modesFor(fields);
  const [wanted, setWanted] = useState(() => modesFor(fields).modes.at(-1) || "");
  const mode = modes.includes(wanted) ? wanted : modes.at(-1) || "";
  const [name, setName] = useState(imported.name.slice(0, 160));
  const [preSend, setPreSend] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const fieldAt = index => Object.keys(fields).find(key => fields[key] === index) || "";
  // One column per field: choosing a field that is already in use moves it here.
  const assign = (index, field) => setFields(current => {
    const next = Object.fromEntries(Object.entries(current).map(([key, value]) => [key, value === index ? null : value]));
    return field ? { ...next, [field]: index } : next;
  });

  async function start(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onStarted(await api("/svc/list-jobs", { method: "POST", body: { import_id: imported.import_id, job_type: mode, mapping: fields, name: name.trim(), pre_send: preSend && mode !== "find" } }));
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={start} className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-4 py-6 lg:px-8">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <Field label="List name" className="w-full max-w-sm">{id => <Input id={id} name="list-name" autoComplete="off" maxLength={160} value={name} onChange={event => setName(event.target.value)} />}</Field>
          <p className="flex items-center gap-2 text-[13px] text-muted"><FileSpreadsheet className="size-4" aria-hidden="true" />{number(imported.rows)} {imported.rows === 1 ? "row" : "rows"}, {number(imported.columns.length)} {imported.columns.length === 1 ? "column" : "columns"}{!imported.has_header && ", no header row"}</p>
        </div>
        {imported.warnings?.length > 0 && <ul className="space-y-1 text-[13px] text-amber-700 dark:text-amber-300">{imported.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>}

        <section aria-labelledby="columns">
          <h2 id="columns" className="mb-2 text-sm font-semibold">Columns</h2>
          <div className="overflow-x-auto rounded-xl border border-line">
            <table className="w-full border-separate border-spacing-0 text-[13px]">
              <thead>
                <tr>{imported.columns.map((column, index) => (
                  <th key={index} scope="col" className={cx("min-w-44 border-b border-r border-line p-2 text-left font-medium last:border-r-0", fieldAt(index) ? "bg-brand-600/10" : "bg-panel")}>
                    <span className="mb-1.5 block max-w-56 truncate px-1 text-muted" title={column}>{column}</span>
                    <Select aria-label={`Use column ${column} as`} value={fieldAt(index)} onChange={event => assign(index, event.target.value)} className="h-8 text-[13px]">
                      <option value="">Not used</option>
                      {FIELDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                    </Select>
                  </th>
                ))}</tr>
              </thead>
              <tbody>
                {imported.preview.slice(0, 6).map((row, rowIndex) => (
                  <tr key={rowIndex}>{imported.columns.map((_, index) => <td key={index} className={cx("h-9 max-w-56 truncate border-b border-r border-line px-3 last:border-r-0", !fieldAt(index) && "text-muted")}>{row[index]}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <fieldset>
          <legend className="mb-2 text-sm font-semibold">Action</legend>
          {!modes.length && <p role="alert" className="text-[13px] text-rose-600 dark:text-rose-400">Set an Email column to verify. To find emails, set a name column and a company, domain or website column.</p>}
          <div className="grid gap-2 sm:grid-cols-3">
            {modes.map(key => (
              <label key={key} className={cx("flex cursor-pointer gap-2.5 rounded-xl border p-3 transition-colors", mode === key ? "border-brand-500 bg-brand-600/10" : "border-line hover:bg-panel")}>
                <input type="radio" name="mode" value={key} checked={mode === key} onChange={() => setWanted(key)} className="mt-0.5 size-4 accent-brand-600" />
                <span className="text-sm font-medium">{MODES[key].label}<span className="mt-0.5 block text-[13px] font-normal text-muted">{MODES[key].help}</span></span>
              </label>
            ))}
          </div>
          {nameOnlyCompany && <p className="mt-2 text-[13px] text-amber-700 dark:text-amber-300">This list has company names but no domains. Domains will be looked up from the names, so fewer emails will be found.</p>}
          {mode && mode !== "find" && (
            <label className="mt-3 inline-flex cursor-pointer items-center gap-2.5 text-[13px]">
              <input type="checkbox" checked={preSend} onChange={event => setPreSend(event.target.checked)} className="size-4 accent-brand-600" />Recheck saved answers over 7 days old
            </label>
          )}
        </fieldset>
      </div>
      <div className="shrink-0 space-y-3 border-t border-line px-4 py-3 lg:px-8">
        <ErrorNote error={error} />
        <div className="flex gap-2">
          <Button type="submit" variant="primary" busy={busy} disabled={!mode}>{mode === "verify" ? "Verify" : mode === "find" ? "Find emails for" : "Process"} {number(imported.rows)} {imported.rows === 1 ? "row" : "rows"}</Button>
          <Button onClick={onBack} disabled={busy}>Choose another file</Button>
        </div>
      </div>
    </form>
  );
}
