import { useEffect, useMemo, useState } from "react";
import { api, download } from "../lib/api.js";
import { number, percent } from "../lib/format.js";
import { go } from "../lib/router.js";
import { MODES, stagesFor, statusMeta, subStatus } from "../lib/verdict.js";
import { Badge, Button, Card, Confirm, Dialog, Empty, ErrorNote, Input, KeyValue, Loading, PageHeader, Pagination, Progress, Stat, cx, useLoad, useToast } from "../ui/kit.jsx";
import { CandidateTable, Confidence, StatusBadge, StepTimeline, VerifyFacts } from "../ui/evidence.jsx";
import { JobBadge } from "./Jobs.jsx";

const PAGE = 50;
const STAGE_LABEL = { queued: "Queued", processing: "Checking rows", retrying: "Retrying greylisted", completed: "Done" };

// Live job state: Server-Sent Events, falling back to polling.
function useJob(id) {
  const loaded = useLoad(() => api(`/svc/list-jobs/${id}`), [id]);
  const [live, setLive] = useState(null);
  useEffect(() => {
    if (typeof EventSource === "undefined") return undefined;
    const source = new EventSource(`/api/app/svc/list-jobs/${id}/events`, { withCredentials: true });
    source.addEventListener("progress", event => setLive(JSON.parse(event.data)));
    source.addEventListener("done", () => source.close());
    source.onerror = () => source.close();
    return () => source.close();
  }, [id]);
  const job = live || loaded.data;
  const active = job && ["queued", "running", "retry_wait"].includes(job.status);
  useEffect(() => {
    if (!active || live) return undefined;
    const timer = setInterval(loaded.reload, 3000);
    return () => clearInterval(timer);
  }, [active, live, loaded.reload]);
  return { job, error: loaded.error, reload: () => { setLive(null); loaded.reload(); } };
}

export default function Job({ id }) {
  const toast = useToast();
  const { job, error, reload } = useJob(id);
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const rows = useLoad(
    () => api(`/svc/list-jobs/${id}/rows`, { query: { status: filter, offset: (page - 1) * PAGE, limit: PAGE } }),
    [id, filter, page, job?.processed],
  );
  const counts = job?.counts || {};
  const total = Object.values(counts).reduce((sum, value) => sum + value, 0);
  const shown = useMemo(() => {
    const items = rows.data?.rows || [];
    const term = search.trim().toLowerCase();
    return term ? items.filter(row => JSON.stringify(row.result.input || []).toLowerCase().includes(term) || (row.result.email || "").includes(term)) : items;
  }, [rows.data, search]);

  if (error && !job) return <ErrorNote error={error} onRetry={reload} />;
  if (!job) return <Loading />;
  const stages = stagesFor(job);
  const columns = job.columns || [];

  async function cancel() {
    try { await api(`/svc/list-jobs/${id}/cancel`, { method: "POST" }); toast.info("Job cancelled"); reload(); } catch (failure) { toast.error(failure.message); }
  }
  async function remove() {
    await api(`/svc/list-jobs/${id}`, { method: "DELETE" });
    toast.success("Job deleted");
    go("#/jobs");
  }
  const exportFile = status => download(`/svc/list-jobs/${id}/export`, "oikko.csv", { status }).catch(failure => toast.error(failure.message));

  return (
    <>
      <PageHeader back={{ href: "#/jobs", label: "Lists & jobs" }} title={job.name || job.filename}
        description={`${MODES[job.job_type]?.label} · ${number(job.total)} rows`}
        actions={<>
          <JobBadge status={job.status} />
          {["queued", "running", "retry_wait"].includes(job.status) && <Button onClick={cancel}>Cancel</Button>}
          <Button onClick={() => exportFile("")} disabled={!total}>Export all</Button>
          <Button variant="ghost" onClick={() => setDeleting(true)}>Delete</Button>
        </>} />

      <Card>
        <ol className="grid grid-cols-4 gap-2">
          {stages.map(stage => (
            <li key={stage.key} className="min-w-0">
              <div className={cx("h-1.5 rounded-full", stage.state === "done" ? "bg-emerald-500" : stage.state === "active" ? "animate-pulse bg-brand-500" : stage.state === "failed" ? "bg-rose-500" : stage.state === "cancelled" ? "bg-slate-400" : "bg-slate-200 dark:bg-slate-700")} />
              <p className={cx("mt-1.5 truncate text-xs font-medium", stage.state === "todo" ? "text-slate-400" : "text-slate-700 dark:text-slate-200")}>{STAGE_LABEL[stage.key]}</p>
            </li>
          ))}
        </ol>
        <div className="mt-4 flex flex-wrap items-center gap-4">
          <div className="min-w-60 flex-1"><Progress value={job.processed} max={job.total} /></div>
          <span className="text-sm tabular-nums text-slate-600 dark:text-slate-300">{number(job.processed)} / {number(job.total)} rows · {job.percent}%</span>
        </div>
        {job.status === "retry_wait" && <p className="mt-2 text-xs text-amber-600">Some servers asked us to try later (greylisting). Retry round {job.retry_round} is scheduled for {new Date(job.retry_at).toLocaleTimeString()}.</p>}
        {job.error && <p className="mt-2 text-xs text-rose-600">Stopped: {job.error}</p>}
      </Card>

      <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        {Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([status, count]) => (
          <button key={status} type="button" onClick={() => { setFilter(filter === status ? "" : status); setPage(1); }}
            className={cx("rounded-2xl text-left ring-2 transition", filter === status ? "ring-brand-400" : "ring-transparent")}>
            <Stat label={statusMeta(status).label} value={count} hint={percent(count, total)} tone={statusMeta(status).tone === "green" ? "green" : statusMeta(status).tone === "red" ? "red" : statusMeta(status).tone === "amber" ? "amber" : undefined} />
          </button>
        ))}
      </div>
      {Object.keys(job.providers || {}).length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-slate-500">
          Mail providers: {Object.entries(job.providers).sort((a, b) => b[1] - a[1]).map(([name, count]) => <Badge key={name}>{name} {number(count)}</Badge>)}
        </div>
      )}

      <Card className="mt-4" padded={false} title={filter ? `${statusMeta(filter).label} rows` : "All rows"}
        subtitle="Your original columns, then Oikko's result. Select a row to see every check."
        actions={<>
          <Input className="w-48" placeholder="Search this page" value={search} onChange={event => setSearch(event.target.value)} />
          {filter && <Button size="sm" onClick={() => exportFile(filter)}>Export {statusMeta(filter).label}</Button>}
          {filter && <Button size="sm" variant="ghost" onClick={() => setFilter("")}>Clear filter</Button>}
        </>}>
        <ErrorNote error={rows.error} />
        {!rows.data ? <Loading /> : shown.length === 0 ? <Empty title={job.processed ? "No rows match" : "Rows appear here as they are checked"} /> : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
              <thead className="bg-slate-50 dark:bg-slate-950/40">
                <tr>
                  <th className="px-3 py-2 text-left text-xs font-semibold text-slate-500">Row</th>
                  {columns.map(column => <th key={column} className="whitespace-nowrap px-3 py-2 text-left text-xs font-semibold text-slate-500">{column}</th>)}
                  <th className="px-3 py-2 text-left text-xs font-semibold text-brand-700 dark:text-brand-300">{job.job_type === "verify" ? "Status" : "Found email"}</th>
                  <th className="px-3 py-2 text-left text-xs font-semibold text-brand-700 dark:text-brand-300">Result</th>
                  <th className="px-3 py-2 text-left text-xs font-semibold text-brand-700 dark:text-brand-300">Confidence</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-900">
                {shown.map(row => {
                  const result = row.result;
                  const found = result.mode === "find" ? result.email : result.normalized;
                  return (
                    <tr key={row.row_no} onClick={() => setSelected(row)} className="cursor-pointer hover:bg-brand-50/40 dark:hover:bg-slate-800/60">
                      <td className="px-3 py-2 text-xs tabular-nums text-slate-400">{row.source_row}</td>
                      {columns.map((column, index) => <td key={column} className="max-w-48 truncate px-3 py-2">{result.input?.[index]}</td>)}
                      <td className="px-3 py-2 font-mono text-xs">{job.job_type === "verify" ? subStatus(result.sub_status) : found || subStatus(result.sub_status) || "—"}</td>
                      <td className="px-3 py-2"><StatusBadge status={row.status} /></td>
                      <td className="px-3 py-2"><Confidence value={result.confidence} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <Pagination page={page} size={PAGE} total={filter ? counts[filter] || 0 : total} onPage={setPage} />
      </Card>

      <RowDrawer row={selected} columns={columns} onClose={() => setSelected(null)} />
      <Confirm open={deleting} title="Delete this job?" onConfirm={remove} onClose={() => setDeleting(false)}>
        The results are removed. The uploaded list stays until it expires.
      </Confirm>
    </>
  );
}

function RowDrawer({ row, columns, onClose }) {
  if (!row) return null;
  const result = row.result;
  const isFind = result.mode === "find";
  const verification = isFind ? result.verification : result;
  return (
    <Dialog open onClose={onClose} wide title={`Row ${row.source_row}`} description={statusMeta(row.status).help}
      footer={<Button onClick={onClose}>Close</Button>}>
      <div className="space-y-5">
        <KeyValue items={columns.map((column, index) => [column, result.input?.[index] || "—"])} />
        <div className="flex flex-wrap items-center gap-3">
          <StatusBadge status={row.status} />
          <span className="font-mono text-sm">{isFind ? result.email || "no email found" : result.normalized || result.email}</span>
          <Confidence value={result.confidence} />
          {isFind && <span className="text-xs text-slate-500">{subStatus(result.sub_status)}</span>}
        </div>
        {verification && <VerifyFacts result={verification} />}
        {isFind && <CandidateTable candidates={result.candidates} />}
        <div>
          <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Evidence trail</h4>
          <StepTimeline steps={result.steps} />
          {isFind && verification?.steps?.length > 0 && (
            <details className="mt-3">
              <summary className="cursor-pointer text-xs text-brand-600">Verifier checks for {verification.email}</summary>
              <div className="mt-2"><StepTimeline steps={verification.steps} /></div>
            </details>
          )}
        </div>
      </div>
    </Dialog>
  );
}
