import { useState } from "react";
import { api, download } from "../lib/api.js";
import { ago, date, number, percent, reason } from "../lib/format.js";
import { go } from "../lib/router.js";
import { Holds, RunBadge } from "../ui/domain.jsx";
import {
  Badge, Button, Card, Confirm, ErrorNote, LinkButton, Loading, Notice, PageHeader, Progress, Stat,
  useLoad, useToast,
} from "../ui/kit.jsx";
import { RunDialog } from "./ListDetail.jsx";

const BLOCKER_ACTIONS = {
  mailbox_missing: "Download “needs verification”, check it with your verifier, then import the results and re-run.",
  routing: "DNS lookups failed or pointed somewhere unusable. Re-run later; most temporary failures clear.",
  mailbox_inconclusive: "Catch-all or unknown mailboxes. Keep them held, or verify again later.",
  policy: "The campaign profile holds these (role inboxes, free providers, risk or low fit).",
  input: "Typos, private relays or unsupported addresses. Fix them in the list.",
  other: "Open the review export to inspect these rows.",
};

export default function RunDetail({ id }) {
  const toast = useToast();
  const [confirm, setConfirm] = useState(false);
  const [rerun, setRerun] = useState(false);
  const [rechecking, setRechecking] = useState(false);
  const { data: run, error, reload } = useLoad(() => api(`/runs/${id}`), [id], {
    poll: current => current && ["QUEUED", "PROCESSING"].includes(current.state),
  });
  if (!run) return error ? <ErrorNote error={error} onRetry={reload} /> : <Loading />;
  const counts = run.counts || {};
  const total = run.submitted_rows ?? run.contact_count;
  const pipeline = run.pipeline;
  const blockers = pipeline?.review_blockers || [];
  const done = run.state === "COMPLETED";
  const summary = run.operator_summary;
  const health = summary?.health;
  const dnsGroup = summary?.groups.find(group => group.code === "NEEDS_DNS_RECHECK");
  async function recheck() {
    setRechecking(true);
    try {
      const result = await api(`/runs/${id}/dns-recheck`, { method: "POST" });
      toast.success(`${number(result.recovered_domains)} of ${number(result.domains_checked)} domains recovered · ${number(result.now_target)} rows became Targets · ${number(result.exhausted_domains)} still failing after 3 attempts.`);
      reload();
    } catch (failure) {
      toast.error(failure.message);
    } finally {
      setRechecking(false);
    }
  }
  async function acknowledge() {
    try {
      await api(`/runs/${id}/acknowledge-degraded`, { method: "POST" });
      reload();
    } catch (failure) {
      toast.error(failure.message);
    }
  }
  const save = (decision, name) => download(`/runs/${id}/export`, name, { decision }).catch(failure => toast.error(failure.message));

  return (
    <>
      <PageHeader back={{ href: `#/lists/${run.list_id}/runs`, label: run.list_name }} title={`Verification run · ${run.profile}`}
        description={`Started ${date(run.created_at)} for ${number(run.contact_count)} contacts. Results are kept until you delete the run.`}
        actions={<>
          <Button variant="ghost" className="text-rose-600" onClick={() => setConfirm(true)}>Delete run</Button>
          <Button onClick={() => setRerun(true)}>Re-run</Button>
        </>} />

      <div className="mb-6 space-y-3">
        {run.state === "QUEUED" && <Notice tone="blue" title="Waiting for the worker">The run starts when the worker process picks it up. Make sure the worker is running.</Notice>}
        {run.state === "FAILED" && <Notice tone="red" title="The run failed">{reason(run.error_code)}. Re-run it; if it keeps failing, check the suppression list and worker logs.</Notice>}
        {health?.degraded && (
          <Notice tone={health.acknowledged ? "blue" : "amber"} title={health.acknowledged ? "Degraded run acknowledged" : "Degraded run: many temporary DNS failures"}
            action={<div className="flex gap-2"><Button size="sm" busy={rechecking} onClick={recheck}>Recheck DNS</Button>{!health.acknowledged && <Button size="sm" variant="ghost" onClick={acknowledge}>Acknowledge</Button>}</div>}>
            {number(health.transient)} of {number(health.rows)} rows ({percent(health.transient, health.rows)}) could not be routed because of temporary DNS failures. Campaigns cannot prepare waves from this run until it is rechecked or acknowledged.
          </Notice>
        )}
        {run.stale_reasons?.map(code => (
          <Notice key={code} tone="amber" title={reason(code)} action={<Button size="sm" onClick={() => setRerun(true)}>Re-run now</Button>}>
            This run does not include those changes yet.
          </Notice>
        ))}
      </div>

      <Card className="mb-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3"><RunBadge state={run.state} /><span className="text-sm text-slate-500">Updated {ago(run.updated_at)}</span></div>
          <span className="text-sm tabular-nums text-slate-600 dark:text-slate-300">{number(run.processed_rows)} of {number(total)} rows checked</span>
        </div>
        <div className="mt-3"><Progress value={run.processed_rows} max={total} tone={run.state === "FAILED" ? "red" : "brand"} /></div>
      </Card>

      <div className="mb-6 grid gap-4 sm:grid-cols-3">
        <Stat label="Targets" value={counts.targets ?? 0} tone="green" hint={`${percent(counts.targets, counts.full)} · unique, releasable addresses`} />
        <Stat label="Review" value={counts.review ?? 0} tone="amber" hint={`${percent(counts.review, counts.full)} · held until resolved`} />
        <Stat label="Excluded" value={counts.rejected ?? 0} tone="red" hint={`${percent(counts.rejected, counts.full)} · must not be sent`} />
      </div>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="min-w-0 space-y-6 lg:col-span-3">
          <Card title="What is holding rows back" subtitle="Each Review row is counted under its main blocker. Fix the biggest group first.">
            {!done ? <p className="text-sm text-slate-500">Available when the run completes.</p> : blockers.length === 0 ? <p className="text-sm text-slate-500">Nothing is in review.</p> : (
              <ul className="space-y-4">
                {blockers.sort((a, b) => b.count - a.count).map(blocker => (
                  <li key={blocker.key}>
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="text-sm font-medium">{blocker.label}</span>
                      <span className="text-sm tabular-nums text-slate-500">{number(blocker.count)} · {percent(blocker.count, counts.review)}</span>
                    </div>
                    <div className="mt-1.5"><Progress value={blocker.count} max={counts.review} tone="amber" /></div>
                    <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{BLOCKER_ACTIONS[blocker.key]}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Checks by stage" subtitle="Every row passes through each stage. Counts add up to the rows checked.">
            {!pipeline ? <Loading /> : (
              <div className="space-y-5">
                {pipeline.stages.map(stage => {
                  const outcomes = stage.outcomes.filter(outcome => outcome.count > 0);
                  return (
                    <div key={stage.key}>
                      <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{stage.label}</p>
                      <div className="flex flex-wrap gap-2">
                        {outcomes.length === 0 ? <span className="text-xs text-slate-400">No rows yet</span> : outcomes.map(outcome => (
                          <Badge key={outcome.key} tone="slate">{outcome.label}: <b className="tabular-nums">{number(outcome.count)}</b></Badge>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </div>
        <div className="min-w-0 space-y-6 lg:col-span-2">
          {done && summary && (
            <Card title="What to do next" subtitle="Unique addresses, grouped by who can unblock them. Spend verification credits only on the first group.">
              <Holds items={summary.groups} />
              {dnsGroup?.count > 0 && (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs text-slate-500">{number(dnsGroup.domains)} domains · retried up to 3 times with backoff{dnsGroup.exhausted ? ` · ${number(dnsGroup.exhausted)} addresses still failing after retries` : ""}.</p>
                  <Button size="sm" busy={rechecking} onClick={recheck}>Recheck DNS by domain</Button>
                </div>
              )}
            </Card>
          )}
          {done && run.needs_verification && (
            <Card title="Verify next" subtitle="Unique addresses that become Targets if a verifier confirms the mailbox.">
              <p className="text-3xl font-semibold tabular-nums">{number(run.needs_verification.addresses)}</p>
              <p className="mt-1 text-sm text-slate-500">Estimated ${run.needs_verification.estimated_cost_usd.toLocaleString()} · {run.needs_verification.price_basis}</p>
              <ol className="mt-4 list-decimal space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
                <li>Download the file below (one <code>email</code> column).</li>
                <li>Upload it to Bouncer or ZeroBounce and download the results.</li>
                <li>Import the results under Mailbox evidence, then re-run.</li>
              </ol>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button variant="primary" disabled={!run.needs_verification.addresses}
                  onClick={() => download(`/runs/${id}/needs-verification`, "verify-these.csv").catch(failure => toast.error(failure.message))}>Download file</Button>
                <LinkButton href="#/evidence">Import results</LinkButton>
              </div>
              <p className="mt-3 text-xs text-slate-500">Check that your verifier’s terms allow this list before uploading it.</p>
            </Card>
          )}
          <Card title="Downloads" subtitle="Includes every original column plus decision, reasons and current release status.">
            <div className="grid gap-2">
              <Button disabled={!done} onClick={() => save("TARGET", "targets.csv")}>Targets ({number(counts.targets)})</Button>
              <Button disabled={!done} onClick={() => save("REVIEW", "review.csv")}>Review ({number(counts.review)})</Button>
              <Button disabled={!done} onClick={() => save("REJECT", "excluded.csv")}>Excluded ({number(counts.rejected)})</Button>
              <Button disabled={!done} onClick={() => save(undefined, "all.csv")}>All rows ({number(counts.full)})</Button>
            </div>
            <p className="mt-3 text-xs text-slate-500">To send, release a wave from a campaign — it re-checks suppression and evidence at that moment.</p>
          </Card>
        </div>
      </div>
      <RunDialog open={rerun} onClose={() => setRerun(false)} listId={run.list_id} defaultProfile={run.profile} />
      <Confirm open={confirm} onClose={() => setConfirm(false)} title="Delete this run?"
        onConfirm={async () => { await api(`/runs/${id}`, { method: "DELETE" }); toast.success("Run deleted."); go(`#/lists/${run.list_id}/runs`); }}>
        The run’s results are removed. Contacts and released waves are not affected.
      </Confirm>
    </>
  );
}
