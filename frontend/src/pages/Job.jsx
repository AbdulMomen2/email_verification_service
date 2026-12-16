import { Ban, Copy, Download, Pencil, RotateCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, download } from "../lib/api.js";
import { date, number } from "../lib/format.js";
import { go, setQuery } from "../lib/router.js";
import { jobActive, MODES, providerLabel, STATUS_ORDER, statusMeta, subStatus } from "../lib/verdict.js";
import { Confidence, Facts, Section, StatusBadge } from "../ui/evidence.jsx";
import { Grid, OpenCell, SelectionBar, StatusTabs, Toolbar } from "../ui/grid.jsx";
import { Button, Confirm, Dialog, Drawer, Empty, ErrorNote, Field, Input, LinkButton, Loading, Menu, Pagination, Progress, SearchBox, Select, Skeleton, useLoad, useToast } from "../ui/kit.jsx";
import { AddressActions, ResultBody, resultEmail } from "../ui/ResultPanel.jsx";

const SIZE = 100;

// Live progress over server-sent events; plain polling when the stream is not available.
function useJob(id) {
  const loaded = useLoad(() => api(`/svc/list-jobs/${id}`), [id]);
  const { reload, setData } = loaded;
  const active = jobActive(loaded.data);
  const [streaming, setStreaming] = useState(false);
  useEffect(() => {
    if (!active || typeof EventSource === "undefined") return undefined;
    const source = new EventSource(`/api/app/svc/list-jobs/${id}/events`);
    source.addEventListener("progress", event => { setStreaming(true); setData(JSON.parse(event.data)); });
    source.addEventListener("done", () => source.close());
    source.onerror = () => { source.close(); setStreaming(false); };
    return () => { source.close(); setStreaming(false); };
    // `active` restarts the stream when a list is resumed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, active]);
  useEffect(() => {
    if (!active || streaming) return undefined;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [active, streaming, reload]);
  return loaded;
}

export default function Job({ id, route, onListChange }) {
  const toast = useToast();
  const { data: job, error, reload } = useJob(id);
  const { status = "", q = "", sort = "row", open = "" } = route.query;
  const page = Math.max(1, Number(route.query.page) || 1);
  const [selected, setSelected] = useState(new Set());
  const [dialog, setDialog] = useState("");
  const [busy, setBusy] = useState("");
  const [blockedAt, setBlockedAt] = useState(0);
  const list = useLoad(() => api(`/svc/list-jobs/${id}/rows`, { query: { status, q, sort, offset: (page - 1) * SIZE, limit: SIZE } }), [id, status, q, sort, page, job?.processed, job?.updated_at, blockedAt]);
  const rows = list.data?.rows || [];
  const openRow = useCallback(row => setQuery({ open: row.row_no + 1 }), []);
  useEffect(() => { setSelected(new Set()); }, [status, q, sort, page]);

  if (error?.status === 404) return <Empty title="This list was deleted" action={<LinkButton size="sm" href="#/jobs">Back to lists</LinkButton>} />;
  if (!job) return error ? <div className="p-4"><ErrorNote error={error} onRetry={reload} /></div> : <Loading />;
  const counts = job.counts || {};
  const active = jobActive(job);
  const unfinished = !active && job.processed < job.total;
  const unknown = (counts.unknown || 0);
  const current = open && rows.find(row => String(row.row_no + 1) === open);

  async function act(name, action) {
    setBusy(name);
    try { await action(); } catch (failure) { toast.error(failure.message); } finally { setBusy(""); }
  }
  const exportRows = query => act("export", () => download(`/svc/list-jobs/${id}/export`, "oikko.csv", query));
  const cancel = () => act("cancel", async () => { await api(`/svc/list-jobs/${id}/cancel`, { method: "POST" }); toast.success("List stopped. Finished results are kept."); reload(); onListChange(); });
  const resume = () => act("resume", async () => { await api(`/svc/list-jobs/${id}/resume`, { method: "POST" }); reload(); onListChange(); });
  const emails = rows.filter(row => selected.has(row.row_no)).map(row => resultEmail(row.result)).filter(value => value?.includes("@"));
  const copy = () => act("copy", async () => {
    await navigator.clipboard.writeText(emails.join("\n")).catch(() => { throw new Error("The browser blocked copying. Use Export instead."); });
    toast.success(emails.length === 1 ? "Email copied" : `${number(emails.length)} emails copied`);
  });
  const block = () => act("block", async () => {
    const outcomes = await Promise.allSettled(emails.map(value => api("/suppressions", { method: "POST", body: { scope: "EMAIL", value, reason: "" } })));
    const failed = outcomes.filter(outcome => outcome.status === "rejected");
    if (failed.length < emails.length) toast.success(`${number(emails.length - failed.length)} blocked`, { label: "View blocked", href: "#/suppression" });
    if (failed.length) toast.error(`${number(failed.length)} could not be blocked: ${failed[0].reason.message}`);
    setSelected(new Set());
    setBlockedAt(value => value + 1);
  });
  async function remove() {
    await api(`/svc/list-jobs/${id}`, { method: "DELETE" });
    toast.success("List deleted");
    onListChange();
    go("#/jobs");
  }

  // The email column of the file is already shown as the result, except where emails were found.
  const sourceColumns = (job.columns || []).map((label, index) => ({ label, index })).filter(({ index }) => !(job.job_type === "verify" && index === job.mapping?.email));
  const columns = [
    { key: "email", label: "Email", render: row => <OpenCell onOpen={() => openRow(row)}>{resultEmail(row.result) || <span className="font-normal text-muted">{subStatus(row.result.sub_status) || "No email"}</span>}</OpenCell> },
    { key: "status", label: "Status", render: row => <StatusBadge status={row.status} pending={active && Boolean(row.retry_at)} title={subStatus(row.result.sub_status)} /> },
    { key: "confidence", label: "Confidence", render: row => <Confidence value={row.result.confidence} /> },
    { key: "provider", label: "Provider", className: "text-muted", render: row => providerLabel(row.result.provider_class || row.result.verification?.provider_class) },
    ...sourceColumns.map(({ label, index }) => ({ key: `source-${index}`, label, render: row => <span title={row.result.input?.[index]}>{row.result.input?.[index]}</span> })),
  ];
  const exportItems = [
    { label: "All results", count: job.processed, onSelect: () => exportRows() },
    ...STATUS_ORDER.filter(key => counts[key]).map(key => ({ label: statusMeta(key).label, count: counts[key], onSelect: () => exportRows({ status: key }) })),
  ];

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 pb-3 pt-4">
        <div className="min-w-0">
          <h2 className="truncate text-lg font-semibold">{job.name || job.filename}</h2>
          <p className="text-[13px] text-muted">{MODES[job.job_type]?.label}, {number(job.total)} {job.total === 1 ? "row" : "rows"}, added {date(job.created_at)}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {active && <Button size="sm" busy={busy === "cancel"} onClick={cancel}>Stop</Button>}
          {unfinished && <Button size="sm" variant="primary" icon={RotateCw} busy={busy === "resume"} onClick={resume}>Resume</Button>}
          {!active && !unfinished && unknown > 0 && <Button size="sm" icon={RotateCw} busy={busy === "resume"} onClick={resume}>Recheck {number(unknown)} unknown</Button>}
          {job.processed > 0 && <Menu label="Export" icon={Download} busy={busy === "export"} items={exportItems} />}
          <Menu label="More" items={[{ label: "Rename", icon: Pencil, onSelect: () => setDialog("rename") }, { label: "Delete list", icon: Trash2, danger: true, onSelect: () => setDialog("delete") }]} />
        </div>
      </div>
      {error && <div className="px-4 pb-3"><ErrorNote error={error} onRetry={reload} /></div>}
      {["queued", "running"].includes(job.status) && (
        <div className="px-4 pb-3" role="status">
          <Progress value={job.processed} max={job.total} />
          <p className="mt-1.5 text-[13px] tabular-nums text-muted">{job.status === "queued" ? "Waiting to start" : job.retry_round > 0 ? "Rechecking rows that had no answer" : `${number(job.processed)} of ${number(job.total)} rows checked`}</p>
        </div>
      )}
      {job.status === "retry_wait" && <p role="status" className="px-4 pb-3 text-[13px] text-amber-700 dark:text-amber-300">{number(job.waiting)} {job.waiting === 1 ? "row is" : "rows are"} waiting on the mail server. The next check is at {date(job.retry_at)}. Everything else is ready to export.</p>}
      {job.status === "failed" && <p role="alert" className="px-4 pb-3 text-[13px] text-rose-600 dark:text-rose-400">The list stopped because of a server error ({job.error}). {number(job.processed)} of {number(job.total)} rows are done; Resume continues from there.</p>}
      <div className="border-t border-line" />
      <Toolbar>
        <StatusTabs counts={counts} order={[...STATUS_ORDER, ...Object.keys(counts).filter(key => !STATUS_ORDER.includes(key))]} active={status} label={value => statusMeta(value).label} onChange={value => setQuery({ status: value, page: "", open: "" })} />
        <div className="ml-auto flex items-center gap-2">
          <Select aria-label="Sort rows" value={sort} onChange={event => setQuery({ sort: event.target.value === "row" ? "" : event.target.value, page: "", open: "" })} className="h-8 w-48 text-[13px]">
            <option value="row">File order</option><option value="confidence">Highest confidence</option><option value="status">Status</option>
          </Select>
          <SearchBox label="Search rows" value={q} onChange={value => setQuery({ q: value, page: "", open: "" })} className="w-44" />
        </div>
      </Toolbar>
      <SelectionBar count={selected.size} onClear={() => setSelected(new Set())}>
        <Button size="sm" icon={Copy} busy={busy === "copy"} disabled={!emails.length} onClick={copy}>Copy emails</Button>
        <Button size="sm" icon={Download} busy={busy === "export"} onClick={() => exportRows({ rows: [...selected].join() })}>Export</Button>
        <Button size="sm" icon={Ban} busy={busy === "block"} disabled={!emails.length} onClick={block}>Block</Button>
      </SelectionBar>
      {list.error && <div className="p-3"><ErrorNote error={list.error} onRetry={list.reload} /></div>}
      {!list.data ? !list.error && <Skeleton /> : rows.length ? (
        <Grid label={job.name || job.filename} columns={columns} rows={rows} rowKey={row => row.row_no} selected={selected} onSelect={setSelected} onOpen={openRow} openKey={current ? current.row_no : undefined} />
      ) : (
        <div className="flex-1">{status || q
          ? <Empty title="No rows match" action={<Button size="sm" onClick={() => setQuery({ status: "", q: "", page: "" })}>Clear filters</Button>} />
          : <Empty title={active ? "Results appear here as rows are checked" : "No rows were checked"} />}</div>
      )}
      <Pagination page={page} size={SIZE} total={list.data?.total || 0} onPage={value => setQuery({ page: value === 1 ? "" : value, open: "" })} />

      {current && (
        <Drawer key={current.row_no} label={`Row ${number(current.source_row)}`} onClose={() => setQuery({ open: "" })}
          footer={<>
            {resultEmail(current.result) && <AddressActions email={resultEmail(current.result)} onDone={() => setBlockedAt(value => value + 1)} />}
          </>}>
          <ResultBody result={current.result} pending={active && Boolean(current.retry_at)} nextCheck={current.retry_at} onSuggestion={email => { navigator.clipboard?.writeText(email).then(() => toast.success(`${email} copied`), () => toast.info(email)); }} />
          <Section title="From your file"><Facts items={(job.columns || []).map((column, index) => [column, current.result.input?.[index]])} /></Section>
        </Drawer>
      )}
      {dialog === "rename" && <Rename job={job} onClose={() => setDialog("")} onSaved={() => { setDialog(""); reload(); onListChange(); }} />}
      <Confirm open={dialog === "delete"} onClose={() => setDialog("")} onConfirm={remove} confirmLabel="Delete list" title={`Delete “${job.name || job.filename}”?`}>
        <p>All {number(job.processed)} results are removed and can’t be restored.{active && " Rows still being checked are stopped."}</p>
      </Confirm>
    </>
  );
}

function Rename({ job, onClose, onSaved }) {
  const [name, setName] = useState(job.name || job.filename);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function save(event) {
    event.preventDefault();
    if (!name.trim()) return setError(new Error("Enter a name"));
    setBusy(true);
    try {
      await api(`/svc/list-jobs/${job.id}`, { method: "PATCH", body: { name: name.trim() } });
      onSaved();
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
    return undefined;
  }
  return (
    <Dialog open onClose={onClose} title="Rename list" footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="rename" variant="primary" busy={busy}>Save name</Button></>}>
      <form id="rename" onSubmit={save}><Field label="List name" error={error?.message}>{id => <Input id={id} autoComplete="off" maxLength={160} value={name} onChange={event => { setName(event.target.value); setError(null); }} />}</Field></form>
    </Dialog>
  );
}
