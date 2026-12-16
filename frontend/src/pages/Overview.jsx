import { api } from "../lib/api.js";
import { ago, number } from "../lib/format.js";
import { CampaignBadge, RunBadge } from "../ui/domain.jsx";
import { Card, cx, ErrorNote, LinkButton, Loading, PageHeader, Stat, useLoad } from "../ui/kit.jsx";

// The path from a raw prospect file to a measured campaign wave.
function steps(totals, runs, campaigns) {
  const completed = runs.some(run => run.state === "COMPLETED");
  const released = campaigns.some(campaign => campaign.releases > 0);
  const sent = campaigns.some(campaign => campaign.sent > 0);
  return [
    ["Upload a contact list", "Keep every column; Oikko finds the email column.", totals.lists > 0, "#/lists"],
    ["Add your suppression list", "Past unsubscribes, bounces and do-not-contact entries.", totals.suppressions > 0, "#/suppression"],
    ["Run verification", "Syntax, DNS routing, risk and campaign-profile checks.", completed, "#/lists"],
    ["Import mailbox evidence", "Verify the “needs verification” file with Bouncer or ZeroBounce, then import it.", totals.fresh_evidence > 0, "#/evidence"],
    ["Release a campaign wave", "Re-run after importing, then release a wave of Targets.", released, "#/campaigns"],
    ["Import sending outcomes", "Bounces and complaints update suppression and stop rules.", sent, "#/campaigns"],
  ];
}

export default function Overview({ user }) {
  const { data, error, reload } = useLoad(() => api("/overview"), [], {
    poll: current => current?.totals.active_runs > 0,
  });
  if (!data) return error ? <ErrorNote error={error} onRetry={reload} /> : <Loading />;
  const { totals, runs, campaigns } = data;
  const path = steps(totals, runs, campaigns);
  const next = path.find(step => !step[2]);
  return (
    <>
      <PageHeader title={`Hello, ${user.name.split(" ")[0]}`} description={`Workspace: ${user.workspace_name}. Here is where every list and campaign stands.`}
        actions={<><LinkButton href="#/lists">Upload list</LinkButton><LinkButton href="#/campaigns" variant="primary">New campaign</LinkButton></>} />
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Contact lists" value={totals.lists} href="#/lists" />
        <Stat label="Contacts" value={totals.contacts} href="#/lists" />
        <Stat label="Fresh evidence" value={totals.fresh_evidence} hint="Unexpired mailbox checks" href="#/evidence" />
        <Stat label="Suppressed" value={totals.suppressions} href="#/suppression" />
        <Stat label="Campaigns" value={totals.campaigns} href="#/campaigns" />
        <Stat label="Runs in progress" value={totals.active_runs} tone={totals.active_runs ? "amber" : undefined} href="#/runs" />
      </div>
      <div className="mt-6 grid gap-6 lg:grid-cols-5">
        <Card title="Path to your first wave" subtitle={next ? `Next: ${next[0]}` : "Every step is done. Keep importing outcomes after each send."} className="lg:col-span-3">
          <ol className="space-y-3">
            {path.map(([title, detail, done, href], index) => (
              <li key={title}>
                <a href={href} className={cx("flex items-start gap-3 rounded-xl p-3 transition hover:bg-slate-50 dark:hover:bg-slate-800/60", next?.[0] === title && "bg-brand-50/70 ring-1 ring-brand-200 dark:bg-brand-500/10 dark:ring-brand-500/30")}>
                  <span className={cx("mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
                    done ? "bg-emerald-500 text-white" : "bg-slate-200 text-slate-600 dark:bg-slate-700 dark:text-slate-200")}>{done ? "✓" : index + 1}</span>
                  <span>
                    <span className="block text-sm font-medium">{title}</span>
                    <span className="block text-xs text-slate-500 dark:text-slate-400">{detail}</span>
                  </span>
                </a>
              </li>
            ))}
          </ol>
        </Card>
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card title="Recent runs" actions={<a href="#/runs" className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">All runs</a>} padded={false}>
            {runs.length === 0 ? <p className="px-5 py-6 text-sm text-slate-500">No runs yet.</p> : (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {runs.map(run => (
                  <li key={run.id}><a href={`#/runs/${run.id}`} className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-slate-50 dark:hover:bg-slate-800/60">
                    <span className="min-w-0"><span className="block truncate text-sm font-medium">{run.list_name}</span>
                      <span className="block text-xs text-slate-500">{run.profile} · {ago(run.created_at)} · {number(run.counts?.targets)} Targets</span></span>
                    <RunBadge state={run.state} />
                  </a></li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Campaigns" actions={<a href="#/campaigns" className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">All campaigns</a>} padded={false}>
            {campaigns.length === 0 ? <p className="px-5 py-6 text-sm text-slate-500">No campaigns yet.</p> : (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {campaigns.map(campaign => (
                  <li key={campaign.id}><a href={`#/campaigns/${campaign.id}`} className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-slate-50 dark:hover:bg-slate-800/60">
                    <span className="min-w-0"><span className="block truncate text-sm font-medium">{campaign.name}</span>
                      <span className="block text-xs text-slate-500">{campaign.releases} waves · {number(campaign.sent)} sent</span></span>
                    <CampaignBadge state={campaign.status} />
                  </a></li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
