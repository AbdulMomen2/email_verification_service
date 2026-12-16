import { JellyBlobMascot } from "feral-blob";
import { useState } from "react";
import { api, download } from "../lib/api.js";
import { date, number, rate, reason } from "../lib/format.js";
import { go } from "../lib/router.js";
import { CampaignBadge, Holds, ReleaseBadge, RunBadge } from "../ui/domain.jsx";
import {
  Badge, Button, Card, Confirm, cx, Dialog, ErrorNote, Field, FilePicker, Input, KeyValue,
  Loading, Notice, PageHeader, Stat, Table, Textarea, useLoad, useToast,
} from "../ui/kit.jsx";
import { CampaignForm } from "./Campaigns.jsx";

const CHECK = {
  done: ["✓", "bg-emerald-500 text-white"],
  todo: ["•", "bg-slate-200 text-slate-600 dark:bg-slate-700 dark:text-slate-200"],
  warn: ["!", "bg-amber-400 text-white"],
  waiting: ["…", "bg-sky-400 text-white"],
};

function Checklist({ items }) {
  return (
    <ul className="space-y-3">
      {items.map(item => (
        <li key={item.key} className="flex gap-3">
          <span className={cx("mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-bold", CHECK[item.state][1])}>{CHECK[item.state][0]}</span>
          <span><span className="block text-sm font-medium">{item.label}</span><span className="block text-xs text-slate-500 dark:text-slate-400">{item.detail}</span></span>
        </li>
      ))}
    </ul>
  );
}

function ReleaseCard({ campaign, onReleased }) {
  const toast = useToast();
  const preview = useLoad(() => api(`/campaigns/${campaign.id}/release-preview`).catch(error => ({ error })), [campaign.id, campaign.updated_at, campaign.setup_approved_at, campaign.releases.map(item => item.status).join()]);
  const [limit, setLimit] = useState("");
  const [busy, setBusy] = useState(false);
  const [celebrate, setCelebrate] = useState(0);
  const data = preview.data;
  const allowed = data?.releasable ? Math.min(data.releasable, data.max_wave) : 0;
  const blocked = (data?.blockers || []).length > 0;
  async function release() {
    setBusy(true);
    try {
      const created = await api(`/campaigns/${campaign.id}/releases`, { method: "POST", body: { limit: Number(limit || allowed) } });
      setCelebrate(value => value + 1);
      toast.success(`Wave ${created.wave} prepared with ${number(created.row_count)} recipients. Approve it next.`);
      setLimit("");
      onReleased();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card title="Prepare the next wave" subtitle="Takes Targets from the latest run and re-checks the contact, its mailbox evidence and suppression now. Every wave is checked again at approval, download and when marked sent.">
      {!data ? <Loading /> : data.error ? <Notice tone="amber" title="Not ready to prepare a wave">{data.error.message}</Notice> : (
        <div className="space-y-4">
          <div className="flex items-center gap-4">
            <div className="size-20 shrink-0"><JellyBlobMascot mood={data.releasable && !blocked ? "happy" : "hmm"} celebrate={celebrate} eyeStyle="v2" /></div>
            <div>
              <p className="text-3xl font-semibold tabular-nums">{number(data.releasable)}</p>
              <p className="text-sm text-slate-500">eligible now, of {number(data.targets_in_run)} Targets in the run from {date(data.run?.created_at)}. Next wave may hold up to {number(data.max_wave)}.</p>
            </div>
          </div>
          {blocked && (
            <div><p className="mb-2 text-xs font-medium text-rose-600">Blocks the next wave</p><Holds items={data.blockers} tone="red" /></div>
          )}
          {data.held_details?.length > 0 && (
            <details><summary className="cursor-pointer text-xs font-medium text-slate-500">Held recipients ({number(Object.values(data.held).reduce((a, b) => a + b, 0))} reasons)</summary>
              <div className="mt-2"><Holds items={data.held_details} /></div>
            </details>
          )}
          {!blocked && data.releasable > 0 && (
            <div className="flex flex-wrap items-end gap-3">
              <Field label="Recipients in this wave" hint={`At most ${number(data.max_wave)}: 50 for the first wave, then up to twice the last reconciled wave.`}>
                {id => <Input id={id} type="number" min={1} max={allowed} placeholder={String(allowed)} value={limit} onChange={event => setLimit(event.target.value)} className="w-40" />}
              </Field>
              <Button variant="primary" busy={busy} onClick={release}>Prepare wave</Button>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function OutcomesCard({ campaign, onImported }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const stats = campaign.stats;
  async function submit() {
    setBusy(true);
    try {
      const imported = await api(`/campaigns/${campaign.id}/outcomes`, { method: "POST", csv: await file.text() });
      setResult(imported);
      toast.success(`${number(imported.imported)} events imported · ${number(imported.suppressions_added)} added to suppression.`);
      onImported();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  const close = () => { setOpen(false); setFile(null); setResult(null); };
  return (
    <Card title="Sending outcomes" subtitle="Attempts count only recipients matched to a sending-platform record. Rates use attempts, never waves marked as sent."
      actions={<Button size="sm" onClick={() => setOpen(true)}>Import events</Button>}>
      {stats.outcome_status === "AWAITING_OUTCOMES" && (
        <div className="mb-4"><Notice tone="amber" title={`Awaiting outcomes for ${number(stats.awaiting_outcomes)} recipients`}>No sending-platform records match the sent waves yet. Import the event export before reading any rate.</Notice></div>
      )}
      {stats.outcome_status === "PARTIAL" && (
        <div className="mb-4"><Notice tone="amber" title={`${number(stats.awaiting_outcomes)} sent recipients have no record yet`}>Rates cover the {number(stats.attempted)} matched recipients only.</Notice></div>
      )}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Attempted" value={stats.attempted} hint={`${number(stats.handed_off)} handed off`} />
        <Stat label="Delivered" value={stats.counts.delivered} />
        <Stat label="Hard bounce" value={stats.attempted ? rate(stats.hard_bounce_rate) : "—"} tone={stats.hard_bounce_rate > 0.02 ? "red" : stats.attempted ? "green" : undefined} hint={stats.attempted ? `${number(stats.counts.hard_bounce_mailbox)} mailbox bounces` : "Awaiting outcomes"} />
        <Stat label="Complaints" value={stats.attempted ? rate(stats.complaint_rate, 3) : "—"} tone={stats.complaint_rate > 0.003 ? "red" : undefined} hint={stats.attempted ? `${number(stats.counts.complaint)} reports` : "Awaiting outcomes"} />
      </div>
      <div className="mt-4 space-y-2 text-sm text-slate-600 dark:text-slate-300">
        <p>95% upper bound on the true hard-bounce rate: <b>{rate(stats.hard_bounce_upper_95)}</b>{!stats.bound_meaningful && stats.attempted > 0 && " — needs at least 150 sends to be informative."}</p>
        <p className="text-xs text-slate-500">Policy/reputation bounces {number(stats.counts.hard_bounce_policy)} · other hard bounces {number(stats.counts.hard_bounce_other)} · soft bounces {number(stats.counts.soft_bounce)} · unsubscribes {number(stats.counts.unsubscribe)}{stats.unmatched_events ? ` · ${number(stats.unmatched_events)} events did not match a released recipient` : ""}</p>
        {stats.stop_reasons.length > 0 && <Notice tone="red" title="Stop rule triggered">{stats.stop_reasons.map(reason).join(", ")}.</Notice>}
      </div>
      <Dialog open={open} onClose={close} title="Import sending events"
        description="Export events from your sending platform (SendGrid, Mailgun, Brevo…). Hard mailbox bounces, complaints and unsubscribes are suppressed automatically."
        footer={result ? <Button variant="primary" onClick={close}>Done</Button> : <><Button onClick={close}>Cancel</Button><Button variant="primary" busy={busy} disabled={!file} onClick={submit}>Import</Button></>}>
        {result ? (
          <div className="space-y-2 text-sm">
            <p>{number(result.imported)} new events, {number(result.duplicates)} already imported{result.unmatched ? `, ${number(result.unmatched)} did not match a sent recipient` : ""}.</p>
            <div className="flex flex-wrap gap-2">{Object.entries(result.by_class).map(([key, count]) => <Badge key={key}>{key.replaceAll("_", " ")}: {number(count)}</Badge>)}</div>
            <p>{number(result.suppressions_added)} addresses added to suppression.</p>
          </div>
        ) : (
          <div className="space-y-3">
            <FilePicker file={file} onFile={setFile} hint="Columns: email, event, timestamp, smtp_code, enhanced_status, message_id" />
            <p className="text-xs text-slate-500">Only 5.1.x bounces count as “mailbox does not exist”. 5.7.x bounces are reputation or policy and are counted separately.</p>
          </div>
        )}
      </Dialog>
    </Card>
  );
}

function Manifest({ release, onClose }) {
  return (
    <Dialog open={!!release} onClose={onClose} wide title={release ? `Wave ${release.wave} manifest` : ""}
      description="What went into this wave, recorded when it was prepared, plus its approval and reconciliation.">
      {release && (
        <KeyValue items={[
          ...Object.entries(release.manifest).map(([key, value]) => [
            key.replaceAll("_", " "),
            typeof value === "object" ? Object.entries(value).map(([k, v]) => `${reason(k)}: ${number(v)}`).join(" · ") || "none" : String(value),
          ]),
          release.approved_at && ["approved", date(release.approved_at)],
          release.csv_sha256 && ["approved file sha256", release.csv_sha256],
          release.handed_off_at && ["downloaded", date(release.handed_off_at)],
          release.esp_preview && ["ESP preview", release.esp_preview.matches ? "Matches the approved file" : "Does not match"],
          release.reconciliation && ["reconciliation", `${number(release.reconciliation.matched)} matched · ${number(release.reconciliation.missing)} missing${release.reconciliation.note ? ` · ${release.reconciliation.note}` : ""}`],
          release.stale_reasons && ["invalidated because", Object.entries(release.stale_reasons).map(([k, v]) => `${reason(k)}: ${number(v)}`).join(" · ")],
        ]} />
      )}
    </Dialog>
  );
}

function EspPreviewDialog({ release, onClose, onDone }) {
  const toast = useToast();
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const close = () => { setFile(null); setResult(null); onClose(); };
  async function submit() {
    setBusy(true);
    try {
      setResult(await api(`/releases/${release.id}/esp-preview`, { method: "POST", csv: await file.text() }));
      onDone();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={!!release} onClose={close} title={release ? `Compare wave ${release.wave} with the ESP import` : ""}
      description="Export the audience preview from your sending platform after importing the approved file. It must contain exactly the approved recipients."
      footer={result ? <Button variant="primary" onClick={close}>Done</Button> : <><Button onClick={close}>Cancel</Button><Button variant="primary" busy={busy} disabled={!file} onClick={submit}>Compare</Button></>}>
      {result ? (
        <div className="space-y-3 text-sm">
          {result.matches
            ? <Notice tone="green" title="Matches the approved file">{number(result.approved)} recipients, no extras, no duplicates. You can mark the wave sent after sending.</Notice>
            : <Notice tone="red" title="Does not match — do not send">Fix the audience in the sending platform and compare again.</Notice>}
          <KeyValue items={[
            ["Approved recipients", number(result.approved)],
            ["Rows in preview", number(result.rows)],
            ["Missing in ESP", number(result.missing_in_esp)],
            ["Extra in ESP", number(result.extra_in_esp)],
            ["Duplicates in ESP", number(result.duplicates_in_esp)],
            ["Invalid rows", number(result.invalid_in_esp)],
          ]} />
        </div>
      ) : <FilePicker file={file} onFile={setFile} hint="Needs an email column." />}
    </Dialog>
  );
}

function ReconcileDialog({ release, onClose, onDone }) {
  const toast = useToast();
  const [accept, setAccept] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const close = () => { setAccept(false); setNote(""); onClose(); };
  async function submit() {
    setBusy(true);
    try {
      const done = await api(`/releases/${release.id}/reconcile`, { method: "POST", body: { accept_missing: accept, note } });
      toast.success(`Wave ${done.wave} reconciled: ${number(done.reconciliation.matched)} matched, ${number(done.reconciliation.missing)} missing.`);
      close();
      onDone();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={!!release} onClose={close} title={release ? `Reconcile wave ${release.wave}` : ""}
      description="Closes the wave once every recipient has a sending-platform record. The next wave may then grow to twice this one."
      footer={<><Button onClick={close}>Cancel</Button><Button variant="primary" busy={busy} disabled={accept && !note.trim()} onClick={submit}>Reconcile</Button></>}>
      <div className="space-y-3 text-sm">
        <p>Import the event export first. Recipients with no record are counted as missing.</p>
        <label className="flex items-center gap-2"><input type="checkbox" checked={accept} onChange={event => setAccept(event.target.checked)} /> Accept missing records</label>
        {accept && <Field label="Why the gap is acceptable">{id => <Textarea id={id} value={note} onChange={event => setNote(event.target.value)} maxLength={1000} placeholder="For example: the ESP export lags by a day; rechecked on…" />}</Field>}
      </div>
    </Dialog>
  );
}

function AuditDialog({ release, onClose }) {
  const sample = useLoad(() => (release ? api(`/releases/${release.id}/audit-sample`, { query: { n: 50 } }) : Promise.resolve(null)), [release?.id]);
  return (
    <Dialog open={!!release} onClose={onClose} wide title={release ? `Audit sample · wave ${release.wave}` : ""}
      description="A repeatable sample of up to 50 recipients with the evidence that justifies each one. Check them by hand before handoff.">
      {!sample.data ? <Loading /> : (
        <Table rowKey={row => row.email} rows={sample.data} columns={[
          { key: "email", label: "Email", render: row => <span className="break-all">{row.email}</span> },
          { key: "evidence", label: "Evidence", render: row => <span className="text-xs">{row.evidence_source || "none"} · {date(row.evidence_observed_at)}<br />expires {date(row.evidence_expires_at)}</span> },
          { key: "routing", label: "Route", render: row => <span className="text-xs">{reason(row.routing_status)}</span> },
          { key: "now", label: "Eligible now", render: row => row.eligible_now ? <Badge tone="green">Yes</Badge> : <Badge tone="red">{row.reasons.map(reason).join(", ")}</Badge> },
        ]} />
      )}
    </Dialog>
  );
}

function SetupCard({ campaign, onChanged }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const ready = campaign.checklist.every(item => item.state === "done");
  const health = campaign.run_health;
  async function act(path, message) {
    setBusy(true);
    try {
      await api(path, { method: "POST" });
      toast.success(message);
      onChanged();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card title="Readiness">
      <Checklist items={campaign.checklist} />
      {health?.degraded && !health.acknowledged && (
        <div className="mt-4"><Notice tone="amber" title="The source run is degraded"
          action={<div className="flex gap-2"><a className="text-sm font-medium text-brand-600 underline" href={`#/runs/${campaign.run?.id}`}>Recheck DNS</a><Button size="sm" busy={busy} onClick={() => act(`/runs/${campaign.run.id}/acknowledge-degraded`, "Degraded run acknowledged.")}>Acknowledge</Button></div>}>
          {number(health.transient)} of {number(health.rows)} rows had temporary DNS failures. Recheck them, or acknowledge the run to release anyway.
        </Notice></div>
      )}
      <div className="mt-4 border-t border-slate-200 pt-4 dark:border-slate-700">
        {campaign.setup_approved_at ? (
          <p className="text-sm"><Badge tone="green">Setup approved</Badge> <span className="text-xs text-slate-500">{date(campaign.setup_approved_at)}. Changing the list, profile, sending domain or pause owner withdraws it.</span></p>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-slate-500">{ready ? "Everything is in place. Approve the setup to allow waves." : "Finish every item above, then approve the setup."}</p>
            <Button size="sm" variant="primary" disabled={!ready} busy={busy} onClick={() => act(`/campaigns/${campaign.id}/setup-approval`, "Setup approved.")}>Approve setup</Button>
          </div>
        )}
      </div>
    </Card>
  );
}

function Currency({ row }) {
  if (!["READY", "APPROVED"].includes(row.status)) return null;
  if (row.is_current) return <p className="mt-1 text-xs text-emerald-600">Current</p>;
  const problems = Object.entries(row.current_problems || {}).map(([code, count]) => `${reason(code)} (${number(count)})`).join(", ");
  return <p className="mt-1 text-xs text-rose-600" title={problems}>No longer current: {problems}</p>;
}

export default function CampaignDetail({ id }) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [manifest, setManifest] = useState(null);
  const [cancel, setCancel] = useState(null);
  const [espWave, setEspWave] = useState(null);
  const [reconcileWave, setReconcileWave] = useState(null);
  const [auditWave, setAuditWave] = useState(null);
  const { data: campaign, error, reload } = useLoad(() => api(`/campaigns/${id}`), [id]);
  if (!campaign) return error ? <ErrorNote error={error} onRetry={reload} /> : <Loading />;

  async function run(action, message) {
    try {
      await action();
      if (message) toast.success(message);
    } catch (failure) {
      toast.error(failure.message);
    } finally {
      reload();
    }
  }
  const setStatus = status => run(() => api(`/campaigns/${id}`, { method: "PATCH", body: { status } }));
  const approve = release => run(() => api(`/releases/${release.id}/approve`, { method: "POST" }), `Wave ${release.wave} approved. Download the file next.`);
  const fetchFile = release => run(() => download(`/releases/${release.id}/download`, `wave-${release.wave}.csv`), `Wave ${release.wave} file downloaded. Import it into your sending platform, then compare the preview.`);
  const markSent = release => run(() => api(`/releases/${release.id}`, { method: "PATCH", body: { status: "SENT" } }), `Wave ${release.wave} marked as sent. Import its events, then reconcile.`);

  const columns = [
    { key: "wave", label: "Wave", render: row => <span className="font-semibold">#{row.wave}</span> },
    { key: "created", label: "Prepared", render: row => date(row.created_at) },
    { key: "rows", label: "Recipients", render: row => number(row.row_count), cellClassName: "tabular-nums" },
    { key: "status", label: "Status", render: row => <><ReleaseBadge state={row.status} />{row.sent_at && <p className="mt-1 text-xs text-slate-500">Sent {date(row.sent_at)}</p>}<Currency row={row} /></> },
    { key: "actions", label: "", render: row => (
      <div className="flex flex-wrap justify-end gap-1">
        <Button size="sm" variant="ghost" onClick={() => setManifest(row)}>Manifest</Button>
        {row.status === "READY" && <Button size="sm" variant="primary" onClick={() => approve(row)}>Approve</Button>}
        {row.status === "APPROVED" && <>
          <Button size="sm" variant="ghost" onClick={() => setAuditWave(row)}>Audit sample</Button>
          <Button size="sm" onClick={() => fetchFile(row)}>Download CSV</Button>
          <Button size="sm" disabled={!row.handed_off_at} onClick={() => setEspWave(row)}>Compare ESP preview</Button>
          <Button size="sm" variant="primary" disabled={!row.esp_preview?.matches} title={row.esp_preview?.matches ? "" : "Compare the ESP import preview first"} onClick={() => markSent(row)}>Mark sent</Button>
        </>}
        {row.status === "SENT" && <Button size="sm" variant="primary" onClick={() => setReconcileWave(row)}>Reconcile</Button>}
        {["READY", "APPROVED"].includes(row.status) && <Button size="sm" variant="ghost" className="text-rose-600" onClick={() => setCancel(row)}>Cancel</Button>}
      </div>
    ) },
  ];
  return (
    <>
      <PageHeader back={{ href: "#/campaigns", label: "Campaigns" }} title={campaign.name}
        description={`${campaign.list_name ? `List: ${campaign.list_name}` : "No list attached"} · profile ${campaign.profile_details.name} (${campaign.profile_version || campaign.profile_details.version}) · ${campaign.sending_domain || "no sending domain set"}${campaign.pause_owner ? ` · pause owner: ${campaign.pause_owner}` : ""}`}
        actions={<>
          <CampaignBadge state={campaign.status} />
          {campaign.status === "ACTIVE" && <Button onClick={() => setStatus("PAUSED")}>Pause</Button>}
          {campaign.status === "PAUSED" && <Button onClick={() => setStatus("ACTIVE")}>Resume</Button>}
          {campaign.status !== "COMPLETED" && campaign.releases.length > 0 && <Button onClick={() => setStatus("COMPLETED")}>Mark completed</Button>}
          <Button onClick={() => setEditing(true)}>Edit</Button>
          <Button variant="ghost" className="text-rose-600" onClick={() => setDeleting(true)}>Delete</Button>
        </>} />
      {campaign.notes && <p className="mb-6 max-w-3xl whitespace-pre-line text-sm text-slate-600 dark:text-slate-300">{campaign.notes}</p>}
      <div className="grid gap-6 lg:grid-cols-5">
        <div className="min-w-0 space-y-6 lg:col-span-3">
          {campaign.status === "PAUSED" && <Notice tone="amber" title="Campaign paused">Nothing can be prepared, approved, downloaded or marked sent until it is resumed.</Notice>}
          <ReleaseCard campaign={campaign} onReleased={reload} />
          <OutcomesCard campaign={campaign} onImported={reload} />
          <Card title="Waves" subtitle="Prepare → approve → download → compare the ESP preview → send → mark sent → import events → reconcile." padded={false}
            actions={campaign.list_id && campaign.run && <Button size="sm" variant="ghost" onClick={() => download(`/campaigns/${id}/reconciliation.csv`, "reconciliation.csv").catch(failure => toast.error(failure.message))}>Source-row report</Button>}>
            <Table columns={columns} rows={campaign.releases} rowKey={row => row.id}
              empty={<p className="px-5 py-6 text-sm text-slate-500">No waves prepared yet.</p>} />
          </Card>
        </div>
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <SetupCard campaign={campaign} onChanged={reload} />
          <Card title="Source run">
            {campaign.run ? (
              <div className="space-y-2 text-sm">
                <div className="flex items-center gap-2"><RunBadge state={campaign.run.state} /><span className="text-slate-500">{date(campaign.run.created_at)}</span></div>
                <p>{number(campaign.run.counts?.targets)} Targets · {number(campaign.run.counts?.review)} review · {number(campaign.run.counts?.rejected)} excluded</p>
                <a href={`#/runs/${campaign.run.id}`} className="text-sm font-medium text-brand-600 hover:underline dark:text-brand-300">Open run</a>
              </div>
            ) : <p className="text-sm text-slate-500">No completed run with this profile yet.{campaign.list_id && <> <a className="text-brand-600 underline" href={`#/lists/${campaign.list_id}`}>Open the list</a> to start one.</>}</p>}
          </Card>
          <Card title="Profile rules">
            <p className="text-sm text-slate-600 dark:text-slate-300">{campaign.profile_details.description}</p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Badge tone={campaign.profile_details.allow_role_based ? "green" : "amber"}>Role inboxes {campaign.profile_details.allow_role_based ? "allowed" : "held"}</Badge>
              <Badge tone={campaign.profile_details.allow_free_email ? "green" : "amber"}>Free providers {campaign.profile_details.allow_free_email ? "allowed" : "held"}</Badge>
              <Badge tone="violet">Min fit {campaign.profile_details.minimum_score}</Badge>
            </div>
            <p className="mt-3 text-xs text-slate-500">Stop rules: waves are blocked above 2% hard bounces or 0.3% complaints among attempted recipients. The list and profile are pinned once a wave exists.</p>
          </Card>
        </div>
      </div>
      <CampaignForm open={editing} onClose={() => setEditing(false)} campaign={campaign} onSaved={reload} />
      <Manifest release={manifest} onClose={() => setManifest(null)} />
      <EspPreviewDialog release={espWave} onClose={() => setEspWave(null)} onDone={reload} />
      <ReconcileDialog release={reconcileWave} onClose={() => setReconcileWave(null)} onDone={reload} />
      <AuditDialog release={auditWave} onClose={() => setAuditWave(null)} />
      <Confirm open={!!cancel} onClose={() => setCancel(null)} title={cancel ? `Cancel wave ${cancel.wave}?` : ""} confirmLabel="Cancel wave"
        onConfirm={async () => { await api(`/releases/${cancel.id}`, { method: "PATCH", body: { status: "CANCELLED" } }); toast.success("Wave cancelled; its recipients can be prepared again."); reload(); }}>
        Only cancel if this wave was not sent. Its recipients become available for a later wave.
      </Confirm>
      <Confirm open={deleting} onClose={() => setDeleting(false)} title={`Delete “${campaign.name}”?`}
        onConfirm={async () => { await api(`/campaigns/${id}`, { method: "DELETE" }); toast.success("Campaign deleted."); go("#/campaigns"); }}>
        Waves, manifests and imported outcomes are deleted. Suppression entries created from outcomes are kept.
      </Confirm>
    </>
  );
}
