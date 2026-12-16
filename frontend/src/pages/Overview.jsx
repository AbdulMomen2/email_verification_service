import { api } from "../lib/api.js";
import { ago, number } from "../lib/format.js";
import { CampaignBadge, RunBadge } from "../ui/domain.jsx";
import { Card, ErrorNote, LinkButton, Loading, PageHeader, Stat, useLoad } from "../ui/kit.jsx";

export default function Overview() {
  const { data, error, reload } = useLoad(() => api("/overview"), [], {
    poll: current => current?.totals.active_runs > 0,
  });
  if (!data) return error ? <ErrorNote error={error} onRetry={reload} /> : <Loading />;
  const { totals, runs, campaigns } = data;
  return (
    <>
      <PageHeader title="Campaign overview"
        actions={<><LinkButton href="#/lists">Upload list</LinkButton><LinkButton href="#/campaigns" variant="primary">New campaign</LinkButton></>} />
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Contact lists" value={totals.lists} href="#/lists" />
        <Stat label="Contacts" value={totals.contacts} href="#/lists" />
        <Stat label="Current evidence" value={totals.fresh_evidence} href="#/evidence" />
        <Stat label="Blocked" value={totals.suppressions} href="#/suppression" />
        <Stat label="Campaigns" value={totals.campaigns} href="#/campaigns" />
        <Stat label="Runs in progress" value={totals.active_runs} tone={totals.active_runs ? "amber" : undefined} href="#/runs" />
      </div>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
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
                      <span className="block text-xs text-slate-500">{campaign.releases} {campaign.releases === 1 ? "wave" : "waves"} · {number(campaign.sent)} sent</span></span>
                    <CampaignBadge state={campaign.status} />
                  </a></li>
                ))}
              </ul>
            )}
          </Card>
      </div>
    </>
  );
}
