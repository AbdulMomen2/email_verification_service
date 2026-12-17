import { Ban, Copy, Download, Pencil, RotateCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, download } from "../lib/api.js";
import { ago, date, duration, number } from "../lib/format.js";
import { setQuery } from "../lib/router.js";
import { GROUPS, jobActive, jobPaused, MODES, pauseReason, providerLabel, subStatus } from "../lib/verdict.js";
import { Confidence, Facts, Section, StatusBadge } from "../ui/evidence.jsx";
import { OpenCell } from "../ui/grid.jsx";
import { AddCredits, creditsChanged } from "../ui/credits.jsx";
import { Button, cx, Drawer, Empty, ErrorNote, LinkButton, Loading, Menu, Progress, useLoad, useToast } from "../ui/kit.jsx";
import { LIST_STARTED, listName } from "../ui/listActions.jsx";
import { ProviderMark } from "../ui/marks.jsx";
import { AddressActions, blockedMessage, copyEmails, ResultBody, resultEmail } from "../ui/ResultPanel.jsx";
import { Results, useResults } from "../ui/Results.jsx";

const TONE = { green: "bg-emerald-500", amber: "bg-amber-500", red: "bg-rose-500", slate: "bg-slate-400" };

// Live progress over server-sent events; plain polling when the stream is not available.
function useJob(id, stamp) {
  const loaded = useLoad(() => api(`/svc/list-jobs/${id}`), [id, stamp]);
  const { reload, setData } = loaded;
  // A paused list goes on by itself when credits are added.
  const active = jobActive(loaded.data) || jobPaused(loaded.data);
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

export default function Job({ id, route, stamp, onListChange, onAsk }) {
  const toast = useToast();
  const { data: job, error, reload } = useJob(id, stamp);
  const { open = "" } = route.query;
  const [busy, setBusy] = useState("");
  const view = useResults(route, { path: `/svc/list-jobs/${id}/rows`, facets: `/svc/list-jobs/${id}/facets`, size: 100, deps: [job?.processed, job?.status] });
  const { rows, selected } = view;
  useEffect(() => { creditsChanged(); }, [job?.processed, job?.status]);
  // The sidebar follows at once instead of at its next poll.
  useEffect(() => { if (job?.status) onListChange(); }, [job?.status, onListChange]);
  const openRow = useCallback(row => setQuery({ open: row.row_no + 1 }), []);

  if (error?.status === 404) return <Empty title="This list was deleted" action={<LinkButton size="sm" href="#/jobs">Back to lists</LinkButton>} />;
  if (!job) return error ? <div className="p-4"><ErrorNote error={error} onRetry={reload} /></div> : <Loading />;
  const counts = job.counts || {};
  const active = jobActive(job);
  const paused = jobPaused(job);
  const noCredits = paused && job.pause_reason === "credits";
  const refused = ["invalid", "opted_out"].includes(job.pause_reason);
  const unfinished = !active && !refused && job.processed < job.total;
  const unknown = (counts.unknown || 0);
  const current = open && rows.find(row => String(row.row_no + 1) === open);

  async function act(name, action) {
    setBusy(name);
    try { await action(); } catch (failure) { toast.error(failure.message); } finally { setBusy(""); }
  }
  const exportRows = query => act("export", () => download(`/svc/list-jobs/${id}/export`, "oikko.csv", query));
  const cancel = () => act("cancel", async () => { await api(`/svc/list-jobs/${id}/cancel`, { method: "POST" }); toast.success("List stopped. Finished results are kept."); reload(); onListChange(); });
  const resume = () => act("resume", async () => { await api(`/svc/list-jobs/${id}/resume`, { method: "POST" }); reload(); onListChange(); window.dispatchEvent(new Event(LIST_STARTED)); });
  const emails = rows.filter(row => selected.has(row.row_no)).map(row => resultEmail(row.result)).filter(value => value?.includes("@"));
  const block = () => act("block", async () => {
    const body = view.everything ? { matching: view.matching } : { rows: [...selected] };
    const [message, link] = blockedMessage(await api(`/svc/list-jobs/${id}/block`, { method: "POST", body }));
    toast.success(message, link);
    view.clear();
    view.reload();
  });

  // The email column of the file is already shown as the result, except where emails were found.
  const sourceColumns = (job.columns || []).map((label, index) => ({ label: index === job.mapping?.email ? `${label} (your file)` : label, index })).filter(({ index }) => !(job.job_type === "verify" && index === job.mapping?.email));
  const columns = [
    { key: "email", label: "Email", sort: "email", fixed: true, render: row => <OpenCell before={<ProviderMark provider={row.result.provider_class || row.result.verification?.provider_class} />} onOpen={() => openRow(row)}>{resultEmail(row.result) || <span className="font-normal text-muted">{subStatus(row.result.sub_status) || "No email"}</span>}</OpenCell> },
    { key: "status", label: "Status", sort: "status", render: row => <StatusBadge status={row.status} pending={active && Boolean(row.retry_at)} title={subStatus(row.result.sub_status)} /> },
    { key: "confidence", label: "Confidence", sort: "confidence", render: row => <Confidence value={row.result.confidence} /> },
    ...sourceColumns.map(({ label, index }) => ({ key: `source-${index}`, label, sort: `column:${index}`, render: row => <span title={row.result.input?.[index]}>{row.result.input?.[index]}</span> })),
    { key: "why", label: "Reason", optional: true, className: "text-muted", render: row => [row.result.duplicate_of && `Same as row ${number(row.result.duplicate_of)}`, subStatus(row.result.sub_status)].filter(Boolean).join(". ") },
    { key: "credits", label: "Credits", optional: true, className: "text-muted", render: row => (row.result.billable ? 1 : 0) },
    { key: "provider", label: "Provider", sort: "provider", optional: true, className: "text-muted", render: row => providerLabel(row.result.provider_class || row.result.verification?.provider_class) },
    { key: "when", label: "Checked", sort: "checked", optional: true, className: "text-muted", render: row => <span title={date(row.result.verified_at)}>{row.result.verified_at ? ago(row.result.verified_at) : "—"}</span> },
  ];
  const exportItems = [
    { label: "All results", count: job.processed, onSelect: () => exportRows() },
    ...GROUPS.filter(([key]) => job.groups[key] > 0).map(([key, label, , statuses]) => ({ label, count: job.groups[key], onSelect: () => exportRows({ status: statuses.join() }) })),
  ];

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 pb-3 pt-4">
        <div className="min-w-0">
          <h2 className="truncate text-lg font-semibold">{listName(job)}</h2>
          <p className="text-[13px] text-muted">{MODES[job.job_type]}, {number(job.total)} {job.total === 1 ? "row" : "rows"}, {number(job.credits)} {job.credits === 1 ? "credit" : "credits"} used, added {date(job.created_at)}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {(active || noCredits) && <Button size="sm" busy={busy === "cancel"} onClick={cancel}>Stop</Button>}
          {unfinished && <Button size="sm" variant="primary" icon={RotateCw} busy={busy === "resume"} onClick={resume}>{paused ? "Continue" : "Resume"}</Button>}
          {!active && !unfinished && !refused && unknown > 0 && <Button size="sm" icon={RotateCw} busy={busy === "resume"} onClick={resume}>Recheck {number(unknown)} unknown</Button>}
          {job.processed > 0 && <Menu label="Export" icon={Download} busy={busy === "export"} items={exportItems} />}
          <Menu label="More" items={[{ label: "Rename", icon: Pencil, onSelect: () => onAsk({ type: "rename", job }) }, { label: "Delete list", icon: Trash2, danger: true, onSelect: () => onAsk({ type: "delete", job }) }]} />
        </div>
      </div>
      {error && <div className="px-4 pb-3"><ErrorNote error={error} onRetry={reload} /></div>}
      {["queued", "running"].includes(job.status) && (
        <div className="px-4 pb-3" role="status">
          <Progress value={job.processed} max={job.total} />
          <p className="mt-1.5 text-[13px] tabular-nums text-muted">{job.status === "queued" ? "Waiting to start" : job.retry_round > 0 ? "Rechecking rows that had no answer" : `${number(job.processed)} of ${number(job.total)} rows checked`}{job.estimate && `. ${duration(job.estimate)} left`}</p>
        </div>
      )}
      {paused && (
        <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 pb-3 text-[13px] text-amber-700 dark:text-amber-300">
          <p>{number(job.processed)} of {number(job.total)} rows are done. {pauseReason(job)[1]}</p>{noCredits ? <AddCredits /> : <LinkButton size="sm" href="#/jobs/new">New list</LinkButton>}
        </div>
      )}
      {job.status === "retry_wait" && <p role="status" className="px-4 pb-3 text-[13px] text-amber-700 dark:text-amber-300">{number(job.waiting)} {job.waiting === 1 ? "row is" : "rows are"} waiting on the mail server. The next check is at {date(job.retry_at)}. Everything else is ready to export.</p>}
      {job.status === "failed" && <p role="alert" className="px-4 pb-3 text-[13px] text-rose-600 dark:text-rose-400">The list stopped because of a server error ({job.error}). {number(job.processed)} of {number(job.total)} rows are done; Resume continues from there.</p>}
      {job.processed > 0 && (
        <div className="grid grid-cols-2 gap-2 px-4 pb-4 sm:grid-cols-4" role="group" aria-label="What to do with these emails">
          {GROUPS.map(([key, label, tone, statuses]) => {
            const value = statuses.join();
            const on = view.filters.status === value;
            return (
              <button key={key} type="button" aria-pressed={on} disabled={!job.groups[key] && !on} onClick={() => view.filter({ status: on ? "" : value })}
                className={cx("rounded-xl border px-3 py-2 text-left transition-colors disabled:cursor-default", on ? "border-brand-500 bg-brand-600/10" : "border-line enabled:hover:bg-panel")}>
                <span className="flex items-center gap-1.5 text-[13px] text-muted"><span className={cx("size-2 rounded-full", TONE[tone])} aria-hidden="true" />{label}</span>
                <span className="text-lg font-semibold tabular-nums">{number(job.groups[key])}</span>
              </button>
            );
          })}
        </div>
      )}
      <div className="border-t border-line" />
      <Results view={view} name={`list.${id}`} label={listName(job)} searchLabel="Search rows" columns={columns} rowKey={row => row.row_no} onOpen={openRow} openKey={current ? current.row_no : undefined}
        empty={<Empty title={active ? "Results appear here as rows are checked" : "No rows were checked"} />}
        actions={<>
          {!view.everything && <Button size="sm" icon={Copy} disabled={!emails.length} onClick={() => act("copy", () => copyEmails(emails, toast))}>Copy</Button>}
          <Button size="sm" icon={Download} busy={busy === "export"} onClick={() => exportRows(view.everything ? view.given : { rows: [...selected].join() })}>Export {number(view.count)}</Button>
          <Button size="sm" icon={Ban} busy={busy === "block"} disabled={!view.everything && !emails.length} onClick={block}>Block</Button>
        </>} />

      {current && (
        <Drawer key={current.row_no} label={`Row ${number(current.source_row)}`} onClose={() => setQuery({ open: "" })}
          footer={<>
            {resultEmail(current.result) && <AddressActions email={resultEmail(current.result)} onDone={view.reload} />}
          </>}>
          <ResultBody result={current.result} pending={active && Boolean(current.retry_at)} nextCheck={current.retry_at} onSuggestion={email => { navigator.clipboard?.writeText(email).then(() => toast.success(`${email} copied`), () => toast.info(email)); }}>
            <Section title="From your file"><Facts items={(job.columns || []).map((column, index) => [column, current.result.input?.[index]])} /></Section>
          </ResultBody>
        </Drawer>
      )}
    </>
  );
}
