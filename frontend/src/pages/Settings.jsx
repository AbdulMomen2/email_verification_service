import { useState } from "react";
import { api } from "../lib/api.js";
import { Badge, Button, Card, Field, Input, PageHeader, useLoad, useToast } from "../ui/kit.jsx";

function Form({ title, subtitle, children, onSubmit, busy, label = "Save" }) {
  return (
    <Card title={title} subtitle={subtitle}>
      <form onSubmit={onSubmit} className="space-y-4">
        {children}
        <Button type="submit" variant="primary" busy={busy}>{label}</Button>
      </form>
    </Card>
  );
}

export default function Settings({ user, onUser, features }) {
  const toast = useToast();
  const profiles = useLoad(() => (features.campaigns ? api("/profiles") : Promise.resolve([])), [features.campaigns]);
  const [name, setName] = useState(user.name);
  const [workspace, setWorkspace] = useState({ name: user.workspace_name, sending_domain: user.sending_domain || "" });
  const [password, setPassword] = useState({ current: "", new: "" });
  const [busy, setBusy] = useState("");

  const run = (key, action, message) => async event => {
    event.preventDefault();
    setBusy(key);
    try {
      await action();
      toast.success(message);
      await onUser();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy("");
    }
  };
  return (
    <>
      <PageHeader title="Settings" />
      <div className="grid gap-6 lg:grid-cols-2">
        <Form title="Your profile" label="Save profile" subtitle={user.email} busy={busy === "me"}
          onSubmit={run("me", () => api("/me", { method: "PATCH", body: { name } }), "Profile saved")}>
          <Field label="Name">{id => <Input id={id} required value={name} onChange={event => setName(event.target.value)} />}</Field>
        </Form>
        <Form title="Workspace" label="Save workspace" busy={busy === "ws"}
          onSubmit={run("ws", () => api("/workspace", { method: "PATCH", body: workspace }), "Workspace saved")}>
          <Field label="Workspace name">{id => <Input id={id} required value={workspace.name} onChange={event => setWorkspace({ ...workspace, name: event.target.value })} />}</Field>
          {features.campaigns && <Field label="Default sending domain" hint="Use a separate domain with SPF, DKIM and DMARC configured.">{id => <Input id={id} value={workspace.sending_domain} placeholder="mail.yourcompany.com" onChange={event => setWorkspace({ ...workspace, sending_domain: event.target.value })} />}</Field>}
        </Form>
        <Form title="Change password" subtitle="You’ll be signed out on every device." label="Change password" busy={busy === "pw"}
          onSubmit={run("pw", () => api("/me/password", { method: "POST", body: password }), "Password changed. Sign in with the new one.")}>
          <Field label="Current password">{id => <Input id={id} type="password" autoComplete="current-password" required value={password.current} onChange={event => setPassword({ ...password, current: event.target.value })} />}</Field>
          <Field label="New password" hint="At least 10 characters.">{id => <Input id={id} type="password" autoComplete="new-password" minLength={10} required value={password.new} onChange={event => setPassword({ ...password, new: event.target.value })} />}</Field>
        </Form>
        {features.campaigns && <Card title="Campaign profiles" subtitle="Versioned rules. Changing a rule creates a new version; old runs keep theirs.">
          <ul className="space-y-4">
            {(profiles.data || []).map(profile => (
              <li key={profile.name}>
                <div className="flex flex-wrap items-center gap-2"><span className="text-sm font-semibold">{profile.name}</span><Badge tone="violet">{profile.version}</Badge></div>
                <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{profile.description}</p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Badge tone={profile.allow_role_based ? "green" : "amber"}>Roles {profile.allow_role_based ? "allowed" : "held"}</Badge>
                  <Badge tone={profile.allow_free_email ? "green" : "amber"}>Free email {profile.allow_free_email ? "allowed" : "held"}</Badge>
                  <Badge>Min fit {profile.minimum_score}</Badge>
                </div>
              </li>
            ))}
          </ul>
        </Card>}
      </div>
    </>
  );
}
