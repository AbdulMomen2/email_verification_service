import { useEffect, useState } from "react";
import { api, download } from "../lib/api.js";
import { ago, date, EMAIL_TYPES, number, primaryReason, reason } from "../lib/format.js";
import { go } from "../lib/router.js";
import { DecisionBadge, MailboxBadge, ProfileOptions, ReasonList, RunBadge } from "../ui/domain.jsx";
import {
  Badge, Button, Card, Confirm, Dialog, Empty, ErrorNote, Field, Input, KeyValue, Loading, Notice,
  PageHeader, Pagination, Select, Stat, Table, Tabs, Textarea, useLoad, useToast,
} from "../ui/kit.jsx";

export function RunDialog({ open, onClose, listId, defaultProfile = "logistics-outreach" }) {
  const toast = useToast();
  const profiles = useLoad(() => api("/profiles"), []);
  const [profile, setProfile] = useState(defaultProfile);
  const [busy, setBusy] = useState(false);
  const chosen = profiles.data?.find(item => item.name === profile);
  async function start() {
    setBusy(true);
    try {
      const run = await api(`/lists/${listId}/runs`, { method: "POST", body: { profile } });
      toast.success("Verification started. This page updates as rows are checked.");
      onClose();
      go(`#/runs/${run.id}`);
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={onClose} title="Run verification"
      description="Checks syntax, DNS mail routing, risk signals, current suppression and any imported mailbox evidence for every contact."
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} onClick={start}>Start run</Button></>}>
      <div className="space-y-4">
        <Field label="Campaign profile" hint="The profile decides which addresses can become Targets.">
          {id => <Select id={id} value={profile} onChange={event => setProfile(event.target.value)}><ProfileOptions profiles={profiles.data} /></Select>}
        </Field>
        {chosen && (
          <div className="rounded-xl bg-slate-50 p-4 text-sm dark:bg-slate-800/60">
            <p>{chosen.description}</p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Badge tone={chosen.allow_role_based ? "green" : "amber"}>Role inboxes {chosen.allow_role_based ? "allowed" : "held"}</Badge>
              <Badge tone={chosen.allow_free_email ? "green" : "amber"}>Free providers {chosen.allow_free_email ? "allowed" : "held"}</Badge>
              <Badge tone="violet">Minimum fit {chosen.minimum_score}</Badge>
            </div>
          </div>
        )}
        <Notice tone="blue">The worker process must be running for runs to progress. A run never sends email.</Notice>
      </div>
    </Dialog>
  );
}

function ContactDialog({ contact, columns, listId, onClose, onSaved }) {
  const toast = useToast();
  const [form, setForm] = useState({ email: "", fields: {} });
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const creating = contact === "new";
  useEffect(() => {
    if (contact) setForm(creating ? { email: "", fields: {} } : { email: contact.email, fields: { ...contact.fields } });
  }, [contact, creating]);
  if (!contact) return <Dialog open={false} onClose={onClose} />;
  const result = creating ? null : contact.result;

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    try {
      if (creating) await api(`/lists/${listId}/contacts`, { method: "POST", body: form });
      else await api(`/contacts/${contact.id}`, { method: "PATCH", body: form });
      toast.success(creating ? "Contact added." : "Contact saved. Re-run verification to re-check it.");
      onSaved();
      onClose();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  async function suppress(scope) {
    const value = scope === "EMAIL" ? contact.email : contact.email.split("@").pop();
    try {
      await api("/suppressions", { method: "POST", body: { scope, value, reason: "Added from contact" } });
      toast.success(scope === "EMAIL" ? "Email suppressed." : `Domain ${value} suppressed.`);
      onSaved();
    } catch (error) {
      toast.error(error.message);
    }
  }
  return (
    <Dialog open onClose={onClose} wide title={creating ? "Add contact" : `Contact · row ${contact.row_number}`}
      footer={<>
        {!creating && <Button variant="ghost" className="mr-auto text-rose-600" onClick={() => setConfirm(true)}>Delete</Button>}
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="contact-form" busy={busy}>{creating ? "Add contact" : "Save changes"}</Button>
      </>}>
      <form id="contact-form" onSubmit={save} className="space-y-4">
        <Field label="Email">{id => <Input id={id} required value={form.email} onChange={event => setForm({ ...form, email: event.target.value })} />}</Field>
        <div className="grid gap-4 sm:grid-cols-2">
          {columns.map(column => (
            <Field key={column} label={column}>{id => <Input id={id} value={form.fields[column] || ""} onChange={event => setForm({ ...form, fields: { ...form.fields, [column]: event.target.value } })} />}</Field>
          ))}
        </div>
      </form>
      {!creating && (
        <div className="mt-6 space-y-4 border-t border-slate-100 pt-5 dark:border-slate-800">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold">Verification</h3>
            <DecisionBadge value={contact.decision} />
            {contact.suppressed && <Badge tone="red">Suppressed now</Badge>}
            {contact.changed_since_run && <Badge tone="amber">Edited after the last run</Badge>}
          </div>
          {result ? (
            <>
              <KeyValue items={[
                ["Next action", result.recommended_action?.replaceAll("_", " ").toLowerCase()],
                ["Address type", EMAIL_TYPES[result.email_type] || result.email_type],
                ["Mail routing", reason(result.routing_status) || "Not checked"],
                ["Mailbox", <MailboxBadge key="m" value={result.mailbox_status} />],
                ["Fit score", result.targetability_score !== undefined ? `${result.targetability_score} / 100 (profile ${result.campaign_rules_version})` : "—"],
                result.mailbox_evidence_source && ["Evidence", `${result.mailbox_evidence_source} · ${result.mailbox_evidence_vendor_status} · expires ${date(result.mailbox_evidence_expires_at)}`],
                result.did_you_mean && ["Did you mean", result.did_you_mean],
              ]} />
              <div><p className="mb-1 text-xs font-medium text-slate-500">Why</p><ReasonList codes={result.reason_codes} /></div>
            </>
          ) : <p className="text-sm text-slate-500">This contact has not been through a verification run yet.</p>}
          {contact.evidence_mailbox && !result?.mailbox_evidence_source && (
            <Notice tone="amber">Imported evidence ({contact.evidence_status}) exists for this address but is not in the latest run. Re-run verification to apply it.</Notice>
          )}
          {!contact.suppressed && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={() => suppress("EMAIL")}>Suppress this email</Button>
              <Button size="sm" onClick={() => suppress("DOMAIN")}>Suppress whole domain</Button>
            </div>
          )}
        </div>
      )}
      <Confirm open={confirm} onClose={() => setConfirm(false)} title="Delete this contact?"
        onConfirm={async () => { await api(`/lists/${listId}/contacts/delete`, { method: "POST", body: { ids: [contact.id] } }); onSaved(); onClose(); }}>
        Row {contact.row_number} ({contact.email}) is removed from the list and from future runs and releases.
      </Confirm>
    </Dialog>
  );
}

function Contacts({ list, onChanged }) {
  const toast = useToast();
  const [filters, setFilters] = useState({ q: "", decision: "", sort: "row_asc" });
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(new Set());
  const [open, setOpen] = useState(null);
  const [confirm, setConfirm] = useState(false);
  const size = 50;
  const { data, error, reload } = useLoad(
    () => api(`/lists/${list.id}/contacts`, { query: { ...filters, page, size } }),
    [list.id, filters, page],
  );
  useEffect(() => {
    const timer = setTimeout(() => { setFilters(current => ({ ...current, q: search })); setPage(1); }, 300);
    return () => clearTimeout(timer);
  }, [search]);
  const refresh = () => { reload(); onChanged(); setSelected(new Set()); };
  const visible = list.columns.slice(0, 2);
  const columns = [
    { key: "row", label: "#", render: row => <span className="tabular-nums text-xs text-slate-400">{row.row_number}</span> },
    { key: "email", label: "Email", render: row => (
      <div className="min-w-48">
        <p className="break-all font-medium text-slate-900 dark:text-white">{row.email || <em className="text-slate-400">empty</em>}</p>
        <div className="mt-1 flex flex-wrap gap-1">
          {row.suppressed && <Badge tone="red">Suppressed</Badge>}
          {row.changed_since_run && <Badge tone="amber">Edited</Badge>}
        </div>
      </div>
    ) },
    ...visible.map(column => ({ key: `f-${column}`, label: column, render: row => <span className="block max-w-48 truncate">{row.fields[column] || "—"}</span> })),
    { key: "decision", label: "Decision", render: row => <DecisionBadge value={row.decision} /> },
    { key: "why", label: "Why", render: row => row.result
      ? <span className="block min-w-40 max-w-64 text-xs text-slate-600 dark:text-slate-300">{reason(primaryReason(row.result.reason_codes))}</span>
      : <span className="text-xs text-slate-400">—</span> },
    { key: "mailbox", label: "Mailbox", render: row => <MailboxBadge value={row.result?.mailbox_status || (row.evidence_mailbox ? null : "MAILBOX_UNCHECKED")} /> },
  ];
  return (
    <Card padded={false}>
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 p-4 dark:border-slate-800">
        <Input type="search" placeholder="Search email or any column…" value={search} onChange={event => setSearch(event.target.value)} className="w-full max-w-xs" aria-label="Search contacts" />
        <Select value={filters.decision} onChange={event => { setFilters({ ...filters, decision: event.target.value }); setPage(1); }} className="w-auto" aria-label="Filter by decision">
          <option value="">All decisions</option><option value="TARGET">Targets</option><option value="REVIEW">Review</option>
          <option value="REJECT">Excluded</option><option value="UNVERIFIED">Not verified</option><option value="SUPPRESSED">Suppressed now</option>
        </Select>
        <Select value={filters.sort} onChange={event => setFilters({ ...filters, sort: event.target.value })} className="w-auto" aria-label="Sort">
          <option value="row_asc">File order</option><option value="row_desc">Newest rows first</option><option value="email_asc">Email A–Z</option>
          <option value="score_desc">Highest fit score</option><option value="updated_desc">Recently edited</option>
        </Select>
        <div className="ml-auto flex gap-2">
          {selected.size > 0 && <Button size="sm" variant="danger" onClick={() => setConfirm(true)}>Delete {selected.size}</Button>}
          <Button size="sm" onClick={() => setOpen("new")}>Add contact</Button>
        </div>
      </div>
      {data?.run && data.run.state !== "COMPLETED" && <div className="px-4 pt-3"><Notice tone="blue">A run is {data.run.state?.toLowerCase()}. Decisions below come from the last completed run.</Notice></div>}
      <ErrorNote error={error} onRetry={reload} />
      {!data ? <Loading /> : (
        <>
          <Table columns={columns} rows={data.rows} rowKey={row => row.id} onRowClick={setOpen} selectable selected={selected} onSelect={setSelected}
            empty={<Empty title="No contacts match" mood="hmm">Try a different search or filter.</Empty>} />
          <Pagination page={page} size={size} total={data.total} onPage={setPage} />
        </>
      )}
      <ContactDialog contact={open} columns={list.columns} listId={list.id} onClose={() => setOpen(null)} onSaved={refresh} />
      <Confirm open={confirm} onClose={() => setConfirm(false)} title={`Delete ${selected.size} contacts?`}
        onConfirm={async () => { const result = await api(`/lists/${list.id}/contacts/delete`, { method: "POST", body: { ids: [...selected] } }); toast.success(`Deleted ${result.deleted} contacts.`); refresh(); }}>
        They are removed from this list and from future runs and releases. Earlier released waves keep their snapshot.
      </Confirm>
    </Card>
  );
}

export function RunsTable({ runs, showList }) {
  const columns = [
    { key: "when", label: "Started", render: run => <a href={`#/runs/${run.id}`} className="font-medium hover:text-brand-700">{date(run.created_at)}</a> },
    showList && { key: "list", label: "List", render: run => run.list_name },
    { key: "profile", label: "Profile", render: run => <Badge tone="violet">{run.profile}</Badge> },
    { key: "state", label: "State", render: run => <RunBadge state={run.state} /> },
    { key: "progress", label: "Checked", render: run => `${number(run.processed_rows)} / ${number(run.submitted_rows ?? run.contact_count)}`, cellClassName: "tabular-nums" },
    { key: "targets", label: "Targets", render: run => number(run.counts?.targets), cellClassName: "tabular-nums" },
    { key: "review", label: "Review", render: run => number(run.counts?.review), cellClassName: "tabular-nums" },
    { key: "rejected", label: "Excluded", render: run => number(run.counts?.rejected), cellClassName: "tabular-nums" },
  ].filter(Boolean);
  return <Table columns={columns} rows={runs} rowKey={run => run.id} onRowClick={run => go(`#/runs/${run.id}`)}
    empty={<Empty title="No verification runs yet">Start a run to see Targets, holds and what to verify next.</Empty>} />;
}

function ListSettings({ list, onChanged }) {
  const toast = useToast();
  const [form, setForm] = useState({ name: list.name, description: list.description });
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  async function save(event) {
    event.preventDefault();
    setBusy(true);
    try {
      await api(`/lists/${list.id}`, { method: "PATCH", body: form });
      toast.success("List updated.");
      onChanged();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Details">
        <form onSubmit={save} className="space-y-4">
          <Field label="Name">{id => <Input id={id} required value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} />}</Field>
          <Field label="Description">{id => <Textarea id={id} value={form.description} onChange={event => setForm({ ...form, description: event.target.value })} />}</Field>
          <Button type="submit" variant="primary" busy={busy}>Save</Button>
        </form>
      </Card>
      <Card title="Danger zone">
        <p className="text-sm text-slate-600 dark:text-slate-300">Deleting the list removes its {number(list.contacts)} contacts and every verification run of it. Campaign waves already released keep their snapshot.</p>
        <Button variant="danger" className="mt-4" onClick={() => setConfirm(true)}>Delete list</Button>
      </Card>
      <Confirm open={confirm} onClose={() => setConfirm(false)} title={`Delete “${list.name}”?`}
        onConfirm={async () => { await api(`/lists/${list.id}`, { method: "DELETE" }); toast.success("List deleted."); go("#/lists"); }}>
        This cannot be undone.
      </Confirm>
    </div>
  );
}

export default function ListDetail({ id, tab }) {
  const toast = useToast();
  const [running, setRunning] = useState(false);
  const list = useLoad(() => api(`/lists/${id}`), [id]);
  const runs = useLoad(() => api("/runs", { query: { list_id: id } }), [id], {
    poll: items => items?.some(run => ["QUEUED", "PROCESSING"].includes(run.state)),
  });
  if (!list.data) return list.error ? <ErrorNote error={list.error} onRetry={list.reload} /> : <Loading />;
  const item = list.data;
  const latest = runs.data?.[0];
  return (
    <>
      <PageHeader back={{ href: "#/lists", label: "Contact lists" }} title={item.name}
        description={item.description || `Imported from ${item.source_filename || "manual entry"} · email column “${item.email_column}” · created ${ago(item.created_at)}`}
        actions={<>
          <Button onClick={() => download(`/lists/${id}/export`, "contacts.csv").catch(error => toast.error(error.message))}>Export CSV</Button>
          <Button variant="primary" onClick={() => setRunning(true)}>Run verification</Button>
        </>} />
      <div className="mb-6 grid grid-cols-2 gap-4 md:grid-cols-5">
        <Stat label="Contacts" value={item.contacts} />
        <Stat label="Unique emails" value={item.unique_emails} />
        <Stat label="Duplicates" value={item.duplicates} hint="Same address on several rows" />
        <Stat label="Invalid format" value={item.invalid_syntax} tone={item.invalid_syntax ? "amber" : undefined} />
        <Stat label="Suppressed now" value={item.suppressed} tone={item.suppressed ? "red" : undefined} />
      </div>
      {latest && latest.state === "COMPLETED" && (
        <div className="mb-6"><Notice tone="green" title={`Latest run: ${number(latest.counts?.targets)} Targets, ${number(latest.counts?.review)} in review, ${number(latest.counts?.rejected)} excluded`}
          action={<a href={`#/runs/${latest.id}`} className="text-sm font-medium underline">Open run</a>}>
          Profile {latest.profile} · {ago(latest.created_at)}. Open the run to see what blocks the rest and download the list to verify.
        </Notice></div>
      )}
      <Tabs active={tab} hrefFor={key => `#/lists/${id}/${key}`} tabs={[["contacts", "Contacts", item.contacts], ["runs", "Verification runs", runs.data?.length], ["settings", "Settings"]]} />
      {tab === "contacts" && <Contacts list={item} onChanged={list.reload} />}
      {tab === "runs" && <Card padded={false}>{runs.data ? <RunsTable runs={runs.data} /> : <Loading />}</Card>}
      {tab === "settings" && <ListSettings list={item} onChanged={list.reload} />}
      <RunDialog open={running} onClose={() => setRunning(false)} listId={id} defaultProfile={latest?.profile} />
    </>
  );
}
