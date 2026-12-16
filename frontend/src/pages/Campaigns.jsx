import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { ago, number } from "../lib/format.js";
import { go } from "../lib/router.js";
import { CampaignBadge, ProfileOptions } from "../ui/domain.jsx";
import {
  Badge, Button, Card, Dialog, Empty, ErrorNote, Field, Input, Loading, PageHeader, Select, Table,
  Textarea, useLoad, useToast,
} from "../ui/kit.jsx";

export function CampaignForm({ open, onClose, campaign, onSaved }) {
  const toast = useToast();
  const lists = useLoad(() => api("/lists"), [open]);
  const profiles = useLoad(() => api("/profiles"), []);
  const empty = { name: "", list_id: "", profile: "logistics-outreach", sending_domain: "", pause_owner: "", notes: "" };
  const [form, setForm] = useState(empty);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) setForm(campaign ? { ...empty, ...campaign, list_id: campaign.list_id || "" } : empty);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, campaign]);
  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    const body = { name: form.name, list_id: form.list_id || null, profile: form.profile, sending_domain: form.sending_domain, pause_owner: form.pause_owner, notes: form.notes };
    try {
      const saved = campaign
        ? await api(`/campaigns/${campaign.id}`, { method: "PATCH", body })
        : await api("/campaigns", { method: "POST", body });
      toast.success(campaign ? "Campaign saved." : "Campaign created.");
      onClose();
      if (onSaved) onSaved(saved); else go(`#/campaigns/${saved.id}`);
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  const set = key => event => setForm({ ...form, [key]: event.target.value });
  return (
    <Dialog open={open} onClose={onClose} title={campaign ? "Edit campaign" : "New campaign"}
      description="A campaign sends one list in waves. Each wave is re-checked against suppression and evidence when you release it."
      footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="campaign-form" variant="primary" busy={busy}>{campaign ? "Save" : "Create campaign"}</Button></>}>
      <form id="campaign-form" onSubmit={submit} className="space-y-4">
        <Field label="Name">{id => <Input id={id} required value={form.name} onChange={set("name")} placeholder="US logistics — Q1 outreach" />}</Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Contact list">{id => (
            <Select id={id} value={form.list_id} onChange={set("list_id")}>
              <option value="">Choose a list</option>
              {(lists.data || []).map(list => <option key={list.id} value={list.id}>{list.name} ({number(list.contacts)})</option>)}
            </Select>
          )}</Field>
          <Field label="Sending domain" hint="A separate, authenticated domain.">{id => <Input id={id} value={form.sending_domain} onChange={set("sending_domain")} placeholder="mail.yourcompany.com" />}</Field>
        </div>
        <Field label="Campaign profile" hint="Releases use the latest completed run of the list with this profile.">
          {id => <Select id={id} value={form.profile} onChange={set("profile")}><ProfileOptions profiles={profiles.data} /></Select>}
        </Field>
        <Field label="Pause owner" hint="Who can pause this campaign at any time. Changing it withdraws the setup approval.">{id => <Input id={id} value={form.pause_owner} onChange={set("pause_owner")} placeholder="Name or role" maxLength={160} />}</Field>
        <Field label="Notes">{id => <Textarea id={id} value={form.notes} onChange={set("notes")} placeholder="Offer, audience, approvals…" />}</Field>
      </form>
    </Dialog>
  );
}

export default function Campaigns() {
  const [open, setOpen] = useState(false);
  const { data, error, reload } = useLoad(() => api("/campaigns"), []);
  const columns = [
    { key: "name", label: "Campaign", render: row => <><p className="font-medium">{row.name}</p><p className="text-xs text-slate-500">{row.list_name || "No list attached"}</p></> },
    { key: "status", label: "Status", render: row => <CampaignBadge state={row.status} /> },
    { key: "profile", label: "Profile", render: row => <Badge tone="violet">{row.profile}</Badge> },
    { key: "waves", label: "Waves", render: row => number(row.releases), cellClassName: "tabular-nums" },
    { key: "sent", label: "Sent", render: row => number(row.sent), cellClassName: "tabular-nums" },
    { key: "updated", label: "Updated", render: row => <span className="text-xs text-slate-500">{ago(row.updated_at)}</span> },
  ];
  return (
    <>
      <PageHeader title="Campaigns" description="Release verified Targets in waves, record what was sent and import outcomes to keep every wave safe."
        actions={<Button variant="primary" onClick={() => setOpen(true)}>New campaign</Button>} />
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>
        {!data ? <Loading /> : <Table columns={columns} rows={data} rowKey={row => row.id} onRowClick={row => go(`#/campaigns/${row.id}`)}
          empty={<Empty title="No campaigns yet" action={<Button variant="primary" onClick={() => setOpen(true)}>Create a campaign</Button>}>Create a campaign for a verified list, then release your first wave.</Empty>} />}
      </Card>
      <CampaignForm open={open} onClose={() => setOpen(false)} />
    </>
  );
}
