import { Pause, Play, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api.js";
import { ago, number } from "../lib/format.js";
import { creditsChanged } from "../ui/credits.jsx";
import { Badge, Button, Card, ErrorNote, Field, Input, Loading, PageHeader, Stat, Table, useLoad, useToast } from "../ui/kit.jsx";

// The platform operator's section. The server only answers for OIKKO_SUPERADMIN_EMAILS.
export default function Admin() {
  const overview = useLoad(() => api("/admin/overview"), []);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Super-admin"
        description="The whole platform: workspaces, credits, limits, invites, access requests and mail-server checking. Every change here is recorded."
        actions={<Button icon={RefreshCw} onClick={overview.reload}>Refresh</Button>}
      />
      <ErrorNote error={overview.error} onRetry={overview.reload} />
      {overview.loading && !overview.data ? <Loading /> : overview.data && <Summary data={overview.data} />}
      {overview.data && <Checking checking={overview.data.checking} onChange={overview.reload} />}
      <Workspaces onChange={overview.reload} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Requests onChange={overview.reload} />
        <Invites />
      </div>
    </div>
  );
}

function Summary({ data }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
      <Stat label="Users" value={number(data.users)} hint={`${number(data.workspaces)} ${data.workspaces === 1 ? "workspace" : "workspaces"}`} />
      <Stat label="Lists running" value={number(data.lists_running)} hint={`${number(data.lists_total)} in all`} />
      <Stat label="Credits used" value={number(data.credits_used)} hint={`${number(data.credits_given)} given`} />
      <Stat label="Open requests" value={number(data.open_requests)} tone={data.open_requests ? "amber" : undefined} hint={data.version ? `Version ${data.version}` : undefined} />
    </div>
  );
}

function Checking({ checking, onChange }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const active = checking?.active;
  async function set(paused) {
    setBusy(true);
    try {
      await api("/admin/checking", { method: "PUT", body: { paused, reason } });
      toast.success(paused ? "Mail-server checks paused" : "Mail-server checks may resume");
      setReason("");
      onChange();
    } catch (failure) {
      toast.error(failure.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card
      title="Mail-server checking"
      subtitle={checking?.helo ? `Checks introduce themselves as ${checking.helo}` : undefined}
      actions={<Badge tone={active ? "green" : "amber"}>{active ? "Active" : "Paused"}</Badge>}
    >
      <div className="space-y-3 text-sm">
        {!active && checking?.reason && <p className="text-amber-700 dark:text-amber-300">Why: {checking.reason}</p>}
        <p className="text-muted">
          While paused, finds and verifications still run, without the mail server’s own answer. Checks also pause by
          themselves when our sending domain or server address is on a blocklist; see docs/runbooks/blocklists.md.
        </p>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Reason (shown here)" className="min-w-64 flex-1">
            {id => <Input id={id} value={reason} maxLength={200} onChange={event => setReason(event.target.value)} placeholder="Sending domain on Spamhaus DBL" className="w-full" />}
          </Field>
          <Button variant="secondary" icon={Pause} busy={busy} onClick={() => set(true)}>Pause checks</Button>
          <Button variant="primary" icon={Play} busy={busy} onClick={() => set(false)}>Allow checks</Button>
        </div>
      </div>
    </Card>
  );
}

function Workspaces({ onChange }) {
  const { data, error, loading, reload } = useLoad(() => api("/admin/workspaces"), []);
  const [open, setOpen] = useState(null);
  const columns = [
    { key: "name", label: "Workspace", render: row => <div><p className="font-medium text-ink">{row.name}</p><p className="text-xs text-muted">{row.members || "no members"}</p></div> },
    { key: "credits", label: "Credits", render: row => number(row.credits) },
    { key: "lists", label: "Lists", render: row => `${number(row.lists)}${row.last_list_at ? ` · last ${ago(row.last_list_at)}` : ""}` },
    { key: "limits", label: "Limits", render: row => `${number(row.limits?.daily_leads)} leads a day · ${number(row.limits?.active_lists)} lists at once` },
    { key: "created_at", label: "Since", render: row => ago(row.created_at) },
    { key: "actions", label: "", render: row => <Button size="sm" onClick={() => setOpen(open === row.tenant ? null : row.tenant)}>{open === row.tenant ? "Close" : "Manage"}</Button> },
  ];
  const changed = () => { reload(); onChange(); };
  return (
    <Card title="Workspaces" padded={false}>
      <ErrorNote error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (
        <>
          <Table columns={columns} rows={data} rowKey={row => row.tenant} empty="No workspaces yet." />
          {open && <Manage workspace={data.find(row => row.tenant === open)} onChange={changed} />}
        </>
      )}
    </Card>
  );
}

function Manage({ workspace, onChange }) {
  const toast = useToast();
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [daily, setDaily] = useState(workspace?.limits?.daily_leads ?? "");
  const [lists, setLists] = useState(workspace?.limits?.active_lists ?? "");
  const [busy, setBusy] = useState("");
  if (!workspace) return null;
  async function act(name, work, done) {
    setBusy(name);
    try { await work(); toast.success(done); onChange(); } catch (failure) { toast.error(failure.message); } finally { setBusy(""); }
  }
  const grant = () => act("credits", async () => {
    await api(`/admin/workspaces/${encodeURIComponent(workspace.tenant)}/credits`, { method: "POST", body: { amount: Number(amount), note } });
    setAmount("");
    setNote("");
    creditsChanged(); // the operator's own workspace may be the one that changed
  }, `${number(Number(amount))} credits added to ${workspace.name}`);
  const limit = () => act("limits", () => api(`/admin/workspaces/${encodeURIComponent(workspace.tenant)}/limits`, { method: "PUT", body: { daily_leads: Number(daily) || null, active_lists: Number(lists) || null } }), `Limits of ${workspace.name} saved`);
  return (
    <div className="grid gap-6 border-t border-line p-5 md:grid-cols-2">
      <div className="space-y-3">
        <h3 className="text-sm font-semibold text-ink">Add credits to {workspace.name}</h3>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Credits">{id => <Input id={id} type="number" min="1" value={amount} onChange={event => setAmount(event.target.value)} className="w-28" />}</Field>
          <Field label="Note" className="flex-1">{id => <Input id={id} value={note} maxLength={200} onChange={event => setNote(event.target.value)} placeholder="Paid invoice 12" className="w-full" />}</Field>
          <Button variant="primary" icon={Plus} busy={busy === "credits"} disabled={!(Number(amount) > 0)} onClick={grant}>Add</Button>
        </div>
      </div>
      <div className="space-y-3">
        <h3 className="text-sm font-semibold text-ink">Limits</h3>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Leads a day">{id => <Input id={id} type="number" min="1" value={daily} onChange={event => setDaily(event.target.value)} className="w-32" />}</Field>
          <Field label="Lists at once">{id => <Input id={id} type="number" min="1" value={lists} onChange={event => setLists(event.target.value)} className="w-28" />}</Field>
          <Button busy={busy === "limits"} onClick={limit}>Save limits</Button>
        </div>
      </div>
    </div>
  );
}

const KIND = { access: ["blue", "Wants access"], question: ["slate", "Question"], privacy: ["amber", "Their own data"] };

function Requests({ onChange }) {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad(() => api("/admin/requests"), []);
  async function done(item) {
    try { await api(`/admin/requests/${item.id}/done`, { method: "POST" }); toast.success("Request handled"); reload(); onChange(); } catch (failure) { toast.error(failure.message); }
  }
  async function invite(item) {
    try { await api("/admin/invites", { method: "POST", body: { value: item.email } }); await done(item); toast.success(`${item.email} may now sign up`); } catch (failure) { toast.error(failure.message); }
  }
  return (
    <Card title="Access requests" subtitle="From the public site" padded={false}>
      <ErrorNote error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (
        <Table rowKey={row => row.id} rows={data} empty="No open requests." columns={[
          { key: "who", label: "From", render: row => <div><p className="font-medium text-ink">{row.email}</p>{row.note && <p className="max-w-xs text-xs text-muted">{row.note}</p>}</div> },
          { key: "kind", label: "About", render: row => <Badge tone={(KIND[row.kind] || KIND.question)[0]}>{(KIND[row.kind] || KIND.question)[1]}</Badge> },
          { key: "at", label: "When", render: row => ago(row.at) },
          { key: "actions", label: "", render: row => (
            <div className="flex gap-1.5">
              {row.kind === "access" && <Button size="sm" variant="primary" onClick={() => invite(row)}>Invite</Button>}
              <Button size="sm" onClick={() => done(row)}>Done</Button>
            </div>
          ) },
        ]} />
      )}
    </Card>
  );
}

function Invites() {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad(() => api("/admin/invites"), []);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  async function add(event) {
    event.preventDefault();
    setBusy(true);
    try { await api("/admin/invites", { method: "POST", body: { value: value.trim() } }); toast.success(`${value.trim()} may now sign up`); setValue(""); reload(); } catch (failure) { toast.error(failure.message); } finally { setBusy(false); }
  }
  async function remove(item) {
    try { await api(`/admin/invites/${encodeURIComponent(item.value)}`, { method: "DELETE" }); toast.success("Invite removed"); reload(); } catch (failure) { toast.error(failure.message); }
  }
  return (
    <Card title="Invites" subtitle="An address, or a whole domain such as client.com" padded={false}>
      <form onSubmit={add} className="flex items-end gap-2 border-b border-line p-4">
        <Field label="Address or domain" className="flex-1">{id => <Input id={id} required value={value} maxLength={254} pattern="[A-Za-z0-9.@_+\-]+" onChange={event => setValue(event.target.value)} placeholder="jane@client.com" className="w-full" />}</Field>
        <Button type="submit" variant="primary" icon={Plus} busy={busy}>Invite</Button>
      </form>
      <ErrorNote error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : data && (
        <Table rowKey={row => row.value} rows={data} empty="No invites added here yet. Invites in the server’s settings file still work." columns={[
          { key: "value", label: "May sign up", render: row => <span className="font-medium text-ink">{row.value}</span> },
          { key: "added_at", label: "Added", render: row => `${ago(row.added_at)}${row.added_by ? ` by ${row.added_by}` : ""}` },
          { key: "actions", label: "", render: row => <Button size="sm" icon={Trash2} aria-label={`Remove ${row.value}`} onClick={() => remove(row)}>Remove</Button> },
        ]} />
      )}
    </Card>
  );
}
