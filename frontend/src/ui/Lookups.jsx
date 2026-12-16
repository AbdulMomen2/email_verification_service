import { Ban, Download, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, download } from "../lib/api.js";
import { ago, date } from "../lib/format.js";
import { pollDelay } from "../lib/lookups.js";
import { setQuery } from "../lib/router.js";
import { providerLabel, STATUS_ORDER, statusMeta, subStatus } from "../lib/verdict.js";
import { Confidence, StatusBadge } from "./evidence.jsx";
import { Grid, OpenCell, SelectionBar, StatusTabs, Toolbar } from "./grid.jsx";
import { Button, Confirm, Drawer, Empty, ErrorNote, Loading, Pagination, SearchBox, Skeleton, Spinner, useLoad, useToast } from "./kit.jsx";
import { AddressActions, ResultBody, resultEmail } from "./ResultPanel.jsx";

const SIZE = 50;
const personOf = query => query.full_name || [query.first_name, query.last_name].filter(Boolean).join(" ");
const companyOf = query => query.domain || query.website || query.email || query.company;

// The workspace's saved lookups of one kind, newest first. `running` describes requests
// that are on their way; `refresh` changes when one of them has finished.
export default function Lookups({ kind, route, running = [], refresh, onCheck }) {
  const toast = useToast();
  const { status = "", q = "", open } = route.query;
  const page = Math.max(1, Number(route.query.page) || 1);
  const [selected, setSelected] = useState(new Set());
  const [deleting, setDeleting] = useState(null);
  const [busy, setBusy] = useState("");
  const list = useLoad(() => api("/svc/lookups", { query: { kind, status, q, offset: (page - 1) * SIZE, limit: SIZE } }), [kind, status, q, page, refresh]);
  const rows = list.data?.lookups || [];
  const openRow = useCallback(row => setQuery({ open: row.request_id }), []);

  useEffect(() => { setSelected(new Set()); }, [status, q, page]);
  // Deleting the last row of the last page must not strand the user on an empty page.
  useEffect(() => {
    if (list.data && !list.loading && page > 1 && rows.length === 0) setQuery({ page: Math.max(1, Math.ceil(list.data.total / SIZE)) });
  }, [list.data, list.loading, page, rows.length]);

  // Unfinished checks: quick at first, then once a minute.
  const pending = rows.filter(row => row.status === "pending").map(row => row.request_id).join();
  const tries = useRef(0);
  useEffect(() => { tries.current = 0; }, [pending]);
  useEffect(() => {
    if (!pending || list.loading) return undefined;
    const timer = setTimeout(() => { tries.current += 1; list.reload(); }, pollDelay(tries.current));
    return () => clearTimeout(timer);
  }, [pending, list.loading, list.reload]);

  async function act(name, action) {
    setBusy(name);
    try { await action(); } catch (error) { toast.error(error.message); } finally { setBusy(""); }
  }
  const exportRows = ids => act("export", () => download("/svc/lookups/export", `oikko-${kind}.csv`, ids ? { kind, ids: ids.join() } : { kind, status, q }));
  const emails = rows.filter(row => selected.has(row.request_id)).map(row => resultEmail(row.result)).filter(Boolean);
  const block = () => act("block", async () => {
    const outcomes = await Promise.allSettled(emails.map(value => api("/suppressions", { method: "POST", body: { scope: "EMAIL", value, reason: "" } })));
    const done = outcomes.filter(outcome => outcome.status === "fulfilled").length;
    if (done) toast.success(`${done} blocked`, { label: "View blocked", href: "#/suppression" });
    if (done < emails.length) toast.error(`${emails.length - done} could not be blocked: ${outcomes.find(outcome => outcome.status === "rejected").reason.message}`);
    setSelected(new Set());
    list.reload();
  });
  async function remove() {
    const { deleted } = await api("/svc/lookups/delete", { method: "POST", body: { ids: deleting } });
    toast.success(`${deleted} deleted`);
    if (deleting.includes(open)) setQuery({ open: "" });
    setSelected(new Set());
    list.reload();
  }

  const columns = [
    kind === "find" && { key: "person", label: "Person", render: row => <OpenCell onOpen={() => openRow(row)}>{personOf(row.query) || "—"}</OpenCell> },
    { key: "email", label: "Email", render: row => (kind === "find" ? resultEmail(row.result) || <span className="text-muted">{row.status === "pending" ? "—" : subStatus(row.result.sub_status)}</span> : <OpenCell onOpen={() => openRow(row)}>{row.query.email}</OpenCell>) },
    { key: "status", label: "Status", render: row => <StatusBadge status={row.result.status} pending={row.status === "pending"} /> },
    { key: "confidence", label: "Confidence", render: row => <Confidence value={row.result.confidence} /> },
    kind === "find" && { key: "company", label: "Company", className: "text-muted", render: row => companyOf(row.query) },
    kind === "verify" && { key: "why", label: "Reason", className: "text-muted", render: row => (row.status === "pending" ? "Waiting for the mail server" : subStatus(row.result.sub_status)) },
    { key: "provider", label: "Provider", className: "text-muted", render: row => providerLabel(row.result.provider_class) },
    { key: "when", label: "Checked", className: "text-muted", render: row => <span title={date(row.created_at)}>{ago(row.created_at)}</span> },
  ].filter(Boolean);
  const filtered = Boolean(status || q);

  return (
    <>
      <Toolbar>
        <StatusTabs counts={list.data?.counts || {}} order={STATUS_ORDER} active={status} label={value => statusMeta(value).label} onChange={value => setQuery({ status: value, page: "", open: "" })} />
        <div className="ml-auto flex items-center gap-2">
          <SearchBox label={kind === "find" ? "Search people" : "Search emails"} value={q} onChange={value => setQuery({ q: value, page: "", open: "" })} className="w-44" />
          <Button size="sm" icon={Download} busy={busy === "export" && !selected.size} disabled={!list.data?.total} onClick={() => exportRows()}>Export</Button>
        </div>
      </Toolbar>
      <SelectionBar count={selected.size} onClear={() => setSelected(new Set())}>
        <Button size="sm" icon={Download} busy={busy === "export"} onClick={() => exportRows([...selected])}>Export</Button>
        <Button size="sm" icon={Ban} busy={busy === "block"} disabled={!emails.length} onClick={block}>Block</Button>
        <Button size="sm" icon={Trash2} onClick={() => setDeleting([...selected])}>Delete</Button>
      </SelectionBar>
      {running.map(label => (
        <div key={label} role="status" className="flex h-11 items-center gap-3 border-b border-line px-4 text-[13px]"><Spinner className="size-4" /><span className="truncate">{label}</span></div>
      ))}
      {list.error && <div className="p-3"><ErrorNote error={list.error} onRetry={list.reload} /></div>}
      {!list.data ? !list.error && <Skeleton /> : rows.length ? (
        <Grid label={kind === "find" ? "People searched" : "Emails checked"} columns={columns} rows={rows} rowKey={row => row.request_id}
          selected={selected} onSelect={setSelected} onOpen={openRow} openKey={open} />
      ) : (
        <div className="flex-1">
          {filtered
            ? <Empty title="No results match" action={<Button size="sm" onClick={() => setQuery({ status: "", q: "", page: "" })}>Clear filters</Button>} />
            : !running.length && <Empty title={kind === "find" ? "No searches yet" : "No emails checked yet"} />}
        </div>
      )}
      <Pagination page={page} size={SIZE} total={list.data?.total || 0} onPage={value => setQuery({ page: value === 1 ? "" : value, open: "" })} />
      {open && <LookupDrawer key={open} id={open} row={rows.find(row => row.request_id === open)} stamp={list.data} onCheck={onCheck}
        onChanged={list.reload} onDelete={() => setDeleting([open])} />}
      <Confirm open={Boolean(deleting)} onClose={() => setDeleting(null)} onConfirm={remove} title={deleting?.length === 1 ? "Delete this result?" : `Delete ${deleting?.length} results?`}>
        <p>{deleting?.length === 1 ? "It is" : "They are"} removed from this workspace and can’t be restored.</p>
      </Confirm>
    </>
  );
}

function LookupDrawer({ id, row, stamp, onCheck, onChanged, onDelete }) {
  // A shared or reloaded link may point at a row that is not on this page.
  const loaded = useLoad(() => (row ? Promise.resolve(row) : api(`/svc/lookups/${id}`)), [id, stamp]);
  const [busy, setBusy] = useState(false);
  const item = row || loaded.data;
  const close = () => setQuery({ open: "" });
  async function check(changes) {
    setBusy(true);
    try { await onCheck(item, changes); } finally { setBusy(false); }
  }
  const person = item?.query && personOf(item.query);
  return (
    <Drawer label={item?.kind === "find" ? person || "Person" : "Email check"} onClose={close}
      footer={item && <AddressActions email={resultEmail(item.result)} busy={busy} onDone={onChanged} onRecheck={item.query || item.kind === "verify" ? () => check() : undefined}
        extra={[{ label: "Delete result", icon: Trash2, danger: true, onSelect: onDelete }]} />}>
      {item ? <ResultBody result={item.result} pending={item.status === "pending"} failed={item.status === "failed"} nextCheck={item.next_check_at}
        heading={item.query && item.kind === "find" ? companyOf(item.query) : undefined} onSuggestion={email => check({ email })} />
        : loaded.error ? <ErrorNote error={loaded.error} onRetry={loaded.error.status === 404 ? undefined : loaded.reload} /> : <Loading />}
    </Drawer>
  );
}
