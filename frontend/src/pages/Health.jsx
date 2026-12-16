import { api } from "../lib/api.js";
import { number } from "../lib/format.js";
import { Badge, Button, Card, ErrorNote, Loading, PageHeader, Stat, useLoad } from "../ui/kit.jsx";

const TONE = { pass: "green", warn: "amber", fail: "red", unknown: "slate" };
const MODE = {
  live: ["Live", "Probes connect to real mail servers from this host."],
  fixture: ["Demo", "Probes go to the built-in test mail server."],
  offline: ["Offline", "No probe identity is configured; mailbox checks are skipped."],
};

export default function Health() {
  const health = useLoad(() => api("/svc/probe/health"), []);
  const usage = useLoad(() => api("/svc/usage"), []);
  const data = health.data;
  return (
    <>
      <PageHeader title="Probe health" description="A verifier is only as good as its sending identity and IP reputation. These checks decide how many results can be definite."
        actions={<Button onClick={health.reload} busy={health.loading}>Re-check</Button>} />
      <ErrorNote error={health.error} onRetry={health.reload} />
      {!data ? <Loading /> : (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Mode" className="lg:col-span-1">
            <p className="text-2xl font-semibold">{MODE[data.mode]?.[0]}</p>
            <p className="mt-1 text-sm text-slate-500">{MODE[data.mode]?.[1]}</p>
            <p className="mt-4 text-sm"><Badge tone={data.ready ? "green" : "red"}>{data.ready ? "Ready" : "Not ready"}</Badge> <span className="ml-1 text-slate-600 dark:text-slate-300">{data.summary}</span></p>
            {Object.keys(data.open_circuits || {}).length > 0 && (
              <div className="mt-4">
                <p className="text-xs font-semibold uppercase text-slate-500">Paused mail servers</p>
                {Object.entries(data.open_circuits).map(([host, seconds]) => <p key={host} className="text-xs">{host}: resumes in {Math.ceil(seconds / 60)} min</p>)}
              </div>
            )}
          </Card>
          <Card title="Checks" className="lg:col-span-2" padded={false}>
            <ul className="divide-y divide-slate-100 dark:divide-slate-800">
              {data.checks.map(check => (
                <li key={check.name} className="flex items-start gap-3 px-5 py-3">
                  <Badge tone={TONE[check.status]}>{check.status}</Badge>
                  <div className="min-w-0">
                    <p className="text-sm font-medium">{check.name.replace("dnsbl:", "Blocklist ")}</p>
                    <p className="break-words text-sm text-slate-500">{check.detail}</p>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      )}
      <h2 className="mb-3 mt-8 text-sm font-semibold">Usage, last 30 days</h2>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Verifications" value={usage.data?.totals?.verifications ?? 0} />
        <Stat label="Finds attempted" value={usage.data?.totals?.finds_attempted ?? 0} />
        <Stat label="Emails found (verified)" value={usage.data?.totals?.finds_valid ?? 0} tone="green" />
        <Stat label="Find rate" value={usage.data?.totals?.finds_attempted ? `${Math.round(100 * (usage.data.totals.finds_valid || 0) / usage.data.totals.finds_attempted)}%` : "—"} hint={number(usage.data?.totals?.finds_valid ?? 0) + " verified"} />
      </div>
    </>
  );
}
