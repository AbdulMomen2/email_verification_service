import { Download } from "lucide-react";
import { useState } from "react";
import { api, download } from "../lib/api.js";
import { ago, date, number } from "../lib/format.js";
import { setQuery } from "../lib/router.js";
import { AddCredits, useCredits } from "../ui/credits.jsx";
import { Badge, Button, Card, Confirm, CopyButton, cx, Empty, ErrorNote, Field, Input, PageHeader, Pagination, Select, Skeleton, Stat, Table, useLoad, useToast } from "../ui/kit.jsx";

const SECTIONS = [["account", "Account"], ["workspace", "Workspace"], ["credits", "Credits"], ["webhook", "Webhook"], ["activity", "Activity log"]];
const ACTIONS = {
  sign_in: "Signed in", password_changed: "Changed password", workspace_updated: "Changed workspace settings",
  list_created: "Created list", list_renamed: "Renamed list", list_stopped: "Stopped list", list_resumed: "Resumed list", list_deleted: "Deleted list", list_exported: "Exported list",
  results_exported: "Exported results", results_deleted: "Deleted results", addresses_blocked: "Blocked addresses", addresses_unblocked: "Unblocked addresses",
  blocked_exported: "Exported blocked list", bounces_reported: "Reported bounces", opt_outs_added: "Added opt-outs", health_checked: "Ran mail health checks",
  webhook_changed: "Changed webhook", webhook_removed: "Removed webhook", send_results_added: "Added send results",
};

export default function Settings({ route, user, onUser, features }) {
  const sections = features.campaigns ? [...SECTIONS, ["profiles", "Campaign profiles"]] : SECTIONS;
  const section = sections.some(([key]) => key === route.id) ? route.id : "account";
  return (
    <div className="gap-8 lg:flex">
      <nav aria-label="Settings" className="mb-5 flex gap-1 overflow-x-auto lg:mb-0 lg:w-44 lg:shrink-0 lg:flex-col">
        {sections.map(([key, label]) => (
          <a key={key} href={`#/settings/${key}`} aria-current={section === key ? "page" : undefined}
            className={cx("whitespace-nowrap rounded-lg px-3 py-2 text-sm font-medium transition-colors", section === key ? "bg-raised text-ink" : "text-muted hover:bg-raised hover:text-ink")}>{label}</a>
        ))}
      </nav>
      <div className="min-w-0 flex-1">
        <PageHeader title={sections.find(([key]) => key === section)[1]} actions={section === "activity" ? <ExportActivity action={route.query.action} /> : section === "credits" && <AddCredits size="md" />} />
        {section === "account" && <Account user={user} onUser={onUser} />}
        {section === "workspace" && <Workspace user={user} onUser={onUser} features={features} />}
        {section === "credits" && <Credits route={route} />}
        {section === "webhook" && <Webhook />}
        {section === "activity" && <Activity route={route} />}
        {section === "profiles" && <Profiles />}
      </div>
    </div>
  );
}

// A form that validates, saves, and shows the failure next to what caused it.
function Form({ title, subtitle, label, initial, check, save, saved, children }) {
  const toast = useToast();
  const [values, setValues] = useState(initial);
  const [errors, setErrors] = useState({});
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const bind = name => ({ name, value: values[name], "aria-invalid": Boolean(errors[name]), onChange: event => { setValues({ ...values, [name]: event.target.value }); setErrors({ ...errors, [name]: undefined }); } });
  async function submit(event) {
    event.preventDefault();
    const found = check(values);
    setErrors(found);
    const [first] = Object.keys(found);
    if (first) return event.currentTarget.elements[first]?.focus();
    setBusy(true);
    setError(null);
    try {
      await save(values);
      toast.success(saved);
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
    return undefined;
  }
  return (
    <Card title={title} subtitle={subtitle} className="max-w-xl">
      <form onSubmit={submit} noValidate className="space-y-4">{children(bind, errors)}<ErrorNote error={error} /><Button type="submit" variant="primary" busy={busy}>{label}</Button></form>
    </Card>
  );
}

function Account({ user, onUser }) {
  return (
    <div className="space-y-5">
      <Form title="Profile" subtitle={user.email} label="Save profile" saved="Profile saved" initial={{ name: user.name }} check={values => (values.name.trim() ? {} : { name: "Enter your name" })}
        save={async values => { await api("/me", { method: "PATCH", body: { name: values.name.trim() } }); await onUser(); }}>
        {(bind, errors) => <Field label="Name" error={errors.name}>{id => <Input id={id} autoComplete="name" maxLength={120} {...bind("name")} />}</Field>}
      </Form>
      <Form title="Password" subtitle="Changing it signs you out on every device." label="Change password" saved="Password changed. Sign in with the new one." initial={{ current: "", new: "" }}
        check={values => ({ ...(!values.current && { current: "Enter your current password" }), ...(values.new.length < 10 && { new: "Use at least 10 characters" }) })}
        save={async values => { await api("/me/password", { method: "POST", body: values }); await onUser(); }}>
        {(bind, errors) => (
          <>
            <input type="email" name="username" autoComplete="username" value={user.email} readOnly hidden />
            <Field label="Current password" error={errors.current}>{id => <Input id={id} type="password" autoComplete="current-password" {...bind("current")} />}</Field>
            <Field label="New password" hint="At least 10 characters" error={errors.new}>{id => <Input id={id} type="password" autoComplete="new-password" {...bind("new")} />}</Field>
          </>
        )}
      </Form>
    </div>
  );
}

function Workspace({ user, onUser, features }) {
  return (
    <Form title="Workspace" label="Save workspace" saved="Workspace saved" initial={{ name: user.workspace_name, sending_domain: user.sending_domain || "" }} check={values => (values.name.trim() ? {} : { name: "Enter a workspace name" })}
      save={async values => { await api("/workspace", { method: "PATCH", body: values }); await onUser(); }}>
      {(bind, errors) => (
        <>
          <Field label="Name" error={errors.name}>{id => <Input id={id} autoComplete="organization" maxLength={120} {...bind("name")} />}</Field>
          {features.campaigns && <Field label="Default sending domain" hint="Used for new campaigns">{id => <Input id={id} autoComplete="off" spellCheck={false} placeholder="mail.yourcompany.com…" {...bind("sending_domain")} />}</Field>}
        </>
      )}
    </Form>
  );
}

function Webhook() {
  const toast = useToast();
  const { data, error, reload } = useLoad(() => api("/svc/webhook"), []);
  const [url, setUrl] = useState(null);
  const [secret, setSecret] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState("");
  const [asking, setAsking] = useState(false);
  if (!data) return error ? <ErrorNote error={error} onRetry={reload} /> : <Skeleton rows={3} />;
  const value = url ?? data.url ?? "";
  async function act(name, action) {
    setBusy(name);
    try { await action(); } catch (failure) { if (name === "save") setProblem(failure.message); else toast.error(failure.message); } finally { setBusy(""); }
  }
  const save = event => {
    event.preventDefault();
    if (!value.trim()) return setProblem("Enter an https:// address");
    return act("save", async () => { const saved = await api("/svc/webhook", { method: "PUT", body: { url: value.trim() } }); setSecret(saved.secret); setUrl(null); toast.success("Webhook saved"); reload(); });
  };
  const test = () => act("test", async () => {
    const before = data.last_at;
    await api("/svc/webhook/test", { method: "POST" });
    for (let tries = 0; tries < 12; tries += 1) {
      await new Promise(done => { setTimeout(done, 1000); });
      const now = await api("/svc/webhook");
      if (now.last_at !== before) {
        reload();
        if (now.last_status === "delivered") toast.success("Test event delivered"); else toast.error(`Test event failed: ${now.last_status}`);
        return;
      }
    }
    toast.info("The test event is waiting to be sent. Check back in a minute.");
  });
  const remove = async () => { await api("/svc/webhook", { method: "DELETE" }); setUrl(null); setSecret(""); toast.success("Webhook removed"); reload(); };
  return (
    <Card title="Webhook" subtitle="Sends a signed message to your system when a list finishes, pauses or fails." className="max-w-xl">
      <form onSubmit={save} noValidate className="space-y-4">
        <Field label="Address" error={problem} hint={data.url ? "Saving again creates a new signing secret" : "Must start with https://"}>
          {id => <Input id={id} type="url" autoComplete="off" spellCheck={false} maxLength={2000} aria-invalid={Boolean(problem)} value={value} onChange={event => { setUrl(event.target.value); setProblem(""); }} placeholder="https://yourcompany.com/oikko…" />}
        </Field>
        {secret && (
          <div className="rounded-lg border border-line px-3 py-2 text-[13px]">
            <p className="font-medium">Signing secret</p>
            <div className="flex items-start gap-1"><code className="min-w-0 flex-1 break-all">{secret}</code><CopyButton value={secret} label="Copy secret" /></div>
            <p className="mt-1 text-muted">Copy it now. It is not shown again.</p>
          </div>
        )}
        {data.last_at && <p className="text-[13px] text-muted">Last message: {data.last_status === "delivered" ? "delivered" : data.last_status}, {ago(data.last_at)}</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" busy={busy === "save"}>Save webhook</Button>
          {data.url && <Button busy={busy === "test"} onClick={test}>Send test</Button>}
          {data.url && <Button variant="ghost" onClick={() => setAsking(true)}>Remove</Button>}
        </div>
      </form>
      <Confirm open={asking} onClose={() => setAsking(false)} onConfirm={remove} confirmLabel="Remove webhook" title="Remove the webhook?"><p>Your system is no longer told about lists. Messages that were not delivered yet are dropped.</p></Confirm>
    </Card>
  );
}

const CREDIT_LINES = {
  signup: () => "Free credits for a new workspace",
  grant: entry => [entry.amount < 0 ? "Credits removed" : "Credits added", entry.name].filter(Boolean).join(": "),
  lookup: () => "Single searches and API",
  list: entry => (entry.name === "Deleted list" ? entry.name : <a href={`#/jobs/${entry.ref}`} className="font-medium text-link hover:underline">{entry.name}</a>),
};

function Credits({ route }) {
  const page = Math.max(1, Number(route.query.page) || 1);
  const { credits } = useCredits();
  const { data, error, reload } = useLoad(() => api("/svc/credits/history", { query: { offset: (page - 1) * 50, limit: 50 } }), [page, credits?.balance]);
  return (
    <div className="space-y-4">
      <ErrorNote error={error} onRetry={reload} />
      {credits && (
        <div className="grid grid-cols-2 gap-3 sm:max-w-md">
          <Stat label="Credits left" value={credits.available} hint={credits.held ? `${number(credits.held)} set aside for running checks` : undefined} />
          <Stat label="Price" value="1 credit" hint="per verified email" />
        </div>
      )}
      <Card padded={false}>
        {!data ? !error && <Skeleton rows={4} /> : (
          <>
            <Table rowKey={entry => `${entry.kind}-${entry.ref}-${entry.at}`} rows={data.entries} empty={<Empty title="No credits used yet" />}
              columns={[
                { key: "at", label: "Date", render: entry => <span className="whitespace-nowrap">{date(entry.at)}</span> },
                { key: "kind", label: "Used for", render: entry => CREDIT_LINES[entry.kind]?.(entry) || entry.kind },
                { key: "amount", label: "Credits", cellClassName: "tabular-nums", render: entry => `${entry.amount > 0 ? "+" : "−"}${number(Math.abs(entry.amount))}` },
              ]} />
            <Pagination page={page} size={50} total={data.total} onPage={value => setQuery({ page: value === 1 ? "" : value })} />
          </>
        )}
      </Card>
    </div>
  );
}

function ExportActivity({ action }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  async function run() {
    setBusy(true);
    try { await download("/svc/activity/export", "oikko-activity.csv", { action }); } catch (failure) { toast.error(failure.message); } finally { setBusy(false); }
  }
  return <Button icon={Download} busy={busy} onClick={run}>Export</Button>;
}

function Activity({ route }) {
  const action = route.query.action in ACTIONS ? route.query.action : "";
  const page = Math.max(1, Number(route.query.page) || 1);
  const { data, error, reload } = useLoad(() => api("/svc/activity", { query: { action, offset: (page - 1) * 50, limit: 50 } }), [action, page]);
  return (
    <div className="space-y-4">
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>
        <div className="border-b border-line px-4 py-2.5">
          <Select aria-label="Action" value={action} onChange={event => setQuery({ action: event.target.value, page: "" })} className="h-8 w-56 text-[13px]">
            <option value="">All actions</option>{Object.entries(ACTIONS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </Select>
        </div>
        {!data ? !error && <Skeleton rows={6} /> : (
          <>
            <Table rowKey={event => event.id} rows={data.events} empty={<Empty title={action ? "No activity of this kind" : "No activity yet"} />}
              columns={[
                { key: "at", label: "Time", render: event => <span className="whitespace-nowrap" title={date(event.at)}>{ago(event.at)}</span> },
                { key: "actor", label: "Who" },
                { key: "action", label: "Action", render: event => ACTIONS[event.action] || event.action },
                { key: "target", label: "Details", render: event => <span className="text-muted">{event.target || "—"}</span> },
                { key: "count", label: "Items", cellClassName: "tabular-nums", render: event => (event.count === null ? "—" : number(event.count)) },
              ]} />
            <Pagination page={page} size={50} total={data.total} onPage={value => setQuery({ page: value === 1 ? "" : value })} />
          </>
        )}
      </Card>
    </div>
  );
}

function Profiles() {
  const { data, error, reload } = useLoad(() => api("/profiles"), []);
  if (!data) return error ? <ErrorNote error={error} onRetry={reload} /> : <Skeleton rows={3} />;
  return (
    <Card padded={false}>
      <Table rowKey={profile => profile.name} rows={data}
        columns={[
          { key: "name", label: "Profile", render: profile => <><span className="font-medium">{profile.name}</span><span className="block text-xs text-muted">{profile.version}</span></> },
          { key: "role", label: "Role inboxes", render: profile => <Badge tone={profile.allow_role_based ? "green" : "amber"}>{profile.allow_role_based ? "Allowed" : "Held"}</Badge> },
          { key: "free", label: "Free providers", render: profile => <Badge tone={profile.allow_free_email ? "green" : "amber"}>{profile.allow_free_email ? "Allowed" : "Held"}</Badge> },
          { key: "score", label: "Minimum fit", render: profile => profile.minimum_score },
        ]} />
    </Card>
  );
}
