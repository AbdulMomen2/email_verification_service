import { Ban, Copy, Download, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, download } from "../lib/api.js";
import { ago, date, number } from "../lib/format.js";
import { pollDelay } from "../lib/lookups.js";
import { setQuery } from "../lib/router.js";
import { providerLabel, subStatus } from "../lib/verdict.js";
import { Confidence, StatusBadge } from "./evidence.jsx";
import { OpenCell } from "./grid.jsx";
import { Button, Confirm, Drawer, Empty, ErrorNote, Loading, Spinner, useLoad, useToast } from "./kit.jsx";
import { Initials, ProviderMark } from "./marks.jsx";
import { AddressActions, blockedMessage, copyEmails, ResultBody, resultEmail } from "./ResultPanel.jsx";
import { Results, useResults } from "./Results.jsx";

const personOf = query => query.full_name || [query.first_name, query.last_name].filter(Boolean).join(" ");
const companyOf = query => query.domain || query.website || query.email || query.company;

// The workspace's saved lookups of one kind. `running` describes requests on their way;
// `refresh` changes when one of them has finished.
export default function Lookups({ kind, route, running = [], refresh, onCheck }) {
  const toast = useToast();
  const { open } = route.query;
  const [deleting, setDeleting] = useState(null);
  const [busy, setBusy] = useState("");
  const view = useResults(route, { path: "/svc/lookups", facets: "/svc/lookups/facets", extra: { kind }, size: 50, deps: [refresh] });
  const { list, rows, selected } = view;
  const openRow = useCallback(row => setQuery({ open: row.request_id }), []);

  // Unfinished checks: quick at first, then once a minute.
  const pending = rows.filter(row => row.status === "pending").map(row => row.request_id).join();
  const tries = useRef(0);
  useEffect(() => { tries.current = 0; }, [pending]);
  useEffect(() => {
    if (!pending || list.loading) return undefined;
    const timer = setTimeout(() => { tries.current += 1; view.reload(); }, pollDelay(tries.current));
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, list.loading]);

  async function act(name, action) {
    setBusy(name);
    try { await action(); } catch (error) { toast.error(error.message); } finally { setBusy(""); }
  }
  const target = view.everything ? { kind, matching: view.matching } : { ids: [...selected] };
  const exportRows = chosen => act("export", () => download("/svc/lookups/export", `oikko-${kind}.csv`, { kind, ...(chosen ? { ids: [...selected].join() } : view.given) }));
  const emails = rows.filter(row => selected.has(row.request_id)).map(row => resultEmail(row.result)).filter(value => value?.includes("@"));
  const block = () => act("block", async () => {
    const [message, link] = blockedMessage(await api("/svc/lookups/block", { method: "POST", body: target }));
    toast.success(message, link);
    view.clear();
    view.reload();
  });
  async function remove() {
    const { deleted } = await api("/svc/lookups/delete", { method: "POST", body: deleting.body });
    toast.success(`${number(deleted)} deleted`);
    setQuery({ open: "" });
    view.clear();
    view.reload();
  }

  const columns = [
    kind === "find" && { key: "person", label: "Person", sort: "person", fixed: true, render: row => <OpenCell before={<Initials name={personOf(row.query)} />} onOpen={() => openRow(row)}>{personOf(row.query) || "—"}</OpenCell> },
    { key: "email", label: "Email", sort: "email", fixed: true, render: row => {
      const mark = <ProviderMark provider={row.result.provider_class} />;
      if (kind === "verify") return <OpenCell before={mark} onOpen={() => openRow(row)}>{row.query.email}</OpenCell>;
      const email = resultEmail(row.result);
      return <span className="flex min-w-0 items-center gap-2">{mark}<span className={email ? "truncate" : "truncate text-muted"}>{email || (row.status === "pending" ? "—" : subStatus(row.result.sub_status))}</span></span>;
    } },
    { key: "status", label: "Status", sort: "status", render: row => <StatusBadge status={row.result.status} pending={row.status === "pending"} /> },
    { key: "confidence", label: "Confidence", sort: "confidence", render: row => <Confidence value={row.result.confidence} /> },
    kind === "find" && { key: "company", label: "Company", sort: "company", className: "text-muted", render: row => companyOf(row.query) },
    { key: "why", label: "Reason", optional: kind === "find", className: "text-muted", render: row => (row.status === "pending" ? "Waiting for the mail server" : subStatus(row.result.sub_status)) },
    { key: "provider", label: "Provider", sort: "provider", optional: true, className: "text-muted", render: row => providerLabel(row.result.provider_class) },
    { key: "when", label: "Checked", sort: "checked", className: "text-muted", render: row => <span title={date(row.created_at)}>{ago(row.created_at)}</span> },
  ].filter(Boolean);

  return (
    <>
      <Results view={view} name={kind} label={kind === "find" ? "People searched" : "Emails checked"} searchLabel={kind === "find" ? "Search people" : "Search emails"}
        columns={columns} rowKey={row => row.request_id} openKey={open} onOpen={openRow}
        empty={!running.length && <Empty title={kind === "find" ? "No searches yet" : "No emails checked yet"} />}
        tools={<Button size="sm" icon={Download} busy={busy === "export" && !view.count} disabled={!view.total} onClick={() => exportRows(false)}>Export</Button>}
        actions={<>
          {!view.everything && <Button size="sm" icon={Copy} disabled={!emails.length} onClick={() => act("copy", () => copyEmails(emails, toast))}>Copy</Button>}
          <Button size="sm" icon={Download} busy={busy === "export"} onClick={() => exportRows(!view.everything)}>Export {number(view.count)}</Button>
          <Button size="sm" icon={Ban} busy={busy === "block"} disabled={!view.everything && !emails.length} onClick={block}>Block</Button>
          <Button size="sm" icon={Trash2} onClick={() => setDeleting({ count: view.count, body: target })}>Delete</Button>
        </>}>
        {running.map(label => <div key={label} role="status" className="flex h-11 shrink-0 items-center gap-3 border-b border-line px-4 text-[13px]"><Spinner className="size-4" /><span className="truncate">{label}</span></div>)}
      </Results>
      {open && <LookupDrawer key={open} id={open} row={rows.find(row => row.request_id === open)} stamp={list.data} onCheck={onCheck} onChanged={view.reload} onDelete={() => setDeleting({ count: 1, body: { ids: [open] } })} />}
      <Confirm open={Boolean(deleting)} onClose={() => setDeleting(null)} onConfirm={remove} title={deleting?.count === 1 ? "Delete this result?" : `Delete ${number(deleting?.count)} results?`}>
        <p>{deleting?.count === 1 ? "It is" : "They are"} removed from this workspace and can’t be restored.</p>
      </Confirm>
    </>
  );
}

function LookupDrawer({ id, row, stamp, onCheck, onChanged, onDelete }) {
  // A shared or reloaded link may point at a row that is not on this page.
  const loaded = useLoad(() => (row ? Promise.resolve(row) : api(`/svc/lookups/${id}`)), [id, stamp]);
  const [busy, setBusy] = useState(false);
  const item = row || loaded.data;
  async function check(changes) {
    setBusy(true);
    try { await onCheck(item, changes); } finally { setBusy(false); }
  }
  return (
    <Drawer label={item?.kind === "find" ? personOf(item.query) || "Person" : "Email check"} onClose={() => setQuery({ open: "" })}
      footer={item && <AddressActions email={resultEmail(item.result)} busy={busy} onDone={onChanged} onRecheck={() => check()} extra={[{ label: "Delete result", icon: Trash2, danger: true, onSelect: onDelete }]} />}>
      {item ? <ResultBody result={item.result} pending={item.status === "pending"} failed={item.status === "failed"} nextCheck={item.next_check_at}
        heading={item.kind === "find" ? companyOf(item.query) : undefined} onSuggestion={email => check({ email })} />
        : loaded.error ? <ErrorNote error={loaded.error} onRetry={loaded.error.status === 404 ? undefined : loaded.reload} /> : <Loading />}
    </Drawer>
  );
}
