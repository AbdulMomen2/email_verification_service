import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api.js";
import { ago, date, number } from "../lib/format.js";
import { setQuery } from "../lib/router.js";
import { providerLabel } from "../lib/verdict.js";
import { useHealth } from "../ui/connection.jsx";
import { Badge, Button, Card, CopyButton, ErrorNote, Loading, PageHeader, Progress, Select, Stat, Table, useLoad, useToast } from "../ui/kit.jsx";
import TrendChart from "../ui/TrendChart.jsx";

const RESULT = { pass: ["green", "Passed"], warn: ["amber", "Warning"], fail: ["red", "Failed"], unknown: ["slate", "No answer"] };
const MODE = {
  live: "Mailbox checks connect to real mail servers from this server.",
  fixture: "Mailbox checks go to a sample server on this computer. Only the sample addresses below give real answers.",
  offline: "Mailbox checks are off because this server has no probe identity. Syntax and domain checks still run.",
};
const CHECKS = { mode: "Mail server connection", port_25: "Outbound port 25", ptr: "Reverse DNS", helo_matches_ptr: "Host name match", identity: "Probe identity", public_ip: "Public IP address", blocklists: "Blocklists" };
const LISTS = { "zen.spamhaus.org": ["Spamhaus", "https://check.spamhaus.org/"], "b.barracudacentral.org": ["Barracuda", "https://www.barracudacentral.org/lookups"], "bl.spamcop.net": ["SpamCop", "https://www.spamcop.net/bl.shtml"] };
const SAMPLES = [["known@fixture.example.org", "Valid"], ["nobody@fixture.example.org", "Invalid"], ["anyone@catchall.example.org", "Risky"], ["greylist@fixture.example.org", "Retried"]];

function checkName(name) {
  if (name.startsWith("dnsbl:")) return `${LISTS[name.slice(6)]?.[0] || name.slice(6)} blocklist`;
  if (name.startsWith("dbl:")) return `${name.slice(4)} on Spamhaus’s domain list`;
  if (name === "probing") return "Mail-server checks";
  if (name.startsWith("honesty:")) return `${providerLabel(name.slice(8))} answers`;
  if (name.startsWith("canary:")) return `${providerLabel(name.slice(7))} accuracy`;
  if (name.startsWith("provider:")) return `${providerLabel(name.slice(9).split("@")[0])} mail servers`;
  if (name.includes(".")) return name; // a mail server host
  return CHECKS[name] || name.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
}

// What to do about a check that needs attention.
function fix({ name, status }) {
  if (status === "unknown" && name === "dnsbl:zen.spamhaus.org") return "Spamhaus doesn’t answer through this server’s DNS. Check the public IP on its site: many mail servers refuse a listed address.";
  if (status === "pass" || status === "unknown") return null;
  if (name === "port_25") return "Ask the hosting provider to open outbound port 25 for this server, or move Oikko to a server where it is open.";
  if (name === "ptr") return "In the hosting provider’s control panel, set the reverse DNS of the public IP to the probe host name, and point that name back to the same IP.";
  if (name === "helo_matches_ptr") return "Set OIKKO_PROBE_HELO to the reverse DNS name shown above, then restart Oikko.";
  if (name === "identity") return "Set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM to a domain you control, then restart Oikko.";
  if (name.startsWith("dbl:")) return "Our sending domain is on Spamhaus’s domain list, so mail-server checks are paused. Look it up at check.spamhaus.org, fix the cause, request removal, or move checks to a separate domain (docs/runbooks/blocklists.md).";
  if (name === "probing") return "Finds and verifications still run, without the mail server’s own answer. An operator can allow checks again from the super-admin page once the cause is fixed.";
  if (name.startsWith("dnsbl:")) return "Look up the public IP on the blocklist’s site and follow its removal steps. If the IP is a home or dynamic address, use a server with a static one.";
  if (name.startsWith("honesty:")) return "Its accepted addresses are marked unknown until it behaves as usual again.";
  if (name.startsWith("canary:")) return status === "fail" ? "This provider accepts addresses that don’t exist, so its results are marked unknown until a check is clean again." : "Correct the canary addresses in the OIKKO_CONFIG file: they must be hosted by this provider and include one that does not exist.";
  return null;
}

function Row({ check, children }) {
  const [tone, label] = RESULT[check.status] || RESULT.unknown;
  const list = check.name.startsWith("dnsbl:") && check.status !== "pass" && LISTS[check.name.slice(6)];
  const advice = fix(check);
  return (
    <li className="flex items-start gap-3 px-5 py-3">
      <span className="w-20 shrink-0"><Badge tone={tone}>{label}</Badge></span>
      <div className="min-w-0 flex-1 text-[13px]">
        <p className="text-sm font-medium">{checkName(check.name)}</p>
        {check.detail && <p className="break-words text-muted">{check.detail.replace(/^./, c => c.toUpperCase())}</p>}
        {advice && <p className="mt-1.5">{advice}{list && <> <a href={list[1]} target="_blank" rel="noreferrer" className="font-medium text-link hover:underline">Open {list[0]}</a></>}</p>}
      </div>
      {children}
    </li>
  );
}

export default function Health({ route }) {
  const toast = useToast();
  const { health, error, reload } = useHealth();
  const days = ["1", "7", "30", "90"].includes(route.query.days) ? route.query.days : "7";
  const history = useLoad(() => api("/svc/probe/runs", { query: { days } }), [days]);
  const [busy, setBusy] = useState(false);
  async function runNow() {
    setBusy(true);
    try {
      await api("/svc/probe/runs", { method: "POST" });
      toast.success("Checks finished");
    } catch (failure) {
      toast.error(failure.message);
    } finally {
      setBusy(false);
      history.reload();
      reload();
    }
  }
  const latest = history.data?.latest;
  // Before the first saved run, show the checks that were just made for this page.
  const checks = latest?.checks || health?.checks || [];
  const attention = checks.filter(check => ["warn", "fail"].includes(check.status));
  const addresses = health?.addresses || [];
  const resting = addresses.filter(item => item.paused);
  const fine = checks.filter(check => !attention.includes(check));
  const paused = Object.entries(health?.open_circuits || {});
  const scored = (history.data?.runs || []).filter(run => run.score !== null);
  const state = resting.length || checks.some(check => check.status === "fail") ? ["Failing", "red"] : attention.length ? ["Needs attention", "amber"] : ["Working", "green"];
  return (
    <>
      <PageHeader title="Mail health" description={health && MODE[health.mode]} actions={<Button variant="primary" icon={RefreshCw} busy={busy} onClick={runNow}>Run checks now</Button>} />
      <div className="space-y-5">
        <ErrorNote error={error || history.error} onRetry={() => { reload(); history.reload(); }} />
        {!health || !history.data ? !(error || history.error) && <Loading label="Checking…" /> : (
          <>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Stat label="Status" value={state[0]} tone={state[1]} />
              <Stat label="Health score" value={latest?.score ?? "—"} hint={latest ? "Passed checks out of 100; warnings count half" : undefined} />
              <Stat label="Need attention" value={attention.length + resting.length} tone={attention.length + resting.length ? "amber" : undefined} hint={`of ${number(checks.length + addresses.length)} ${checks.length + addresses.length === 1 ? "check" : "checks"}`} />
              <Stat label="Last checked" value={latest ? ago(latest.finished_at) : "Just now"} hint={latest ? (latest.trigger === "manual" ? "Started by a person" : "Hourly check") : undefined} />
            </div>
            {(attention.length > 0 || paused.length > 0 || resting.length > 0) && (
              <Card title="Needs attention" padded={false}>
                <ul className="divide-y divide-line">
                  {attention.map(check => <Row key={check.name} check={check} />)}
                  {resting.map(item => <Row key={item.id} check={{ name: item.id, status: "fail", detail: `A mail server said this address is on a blocklist. No checks are made from it until ${date(item.paused_until)}. The reply was: ${item.pause_reason}` }} />)}
                  {paused.map(([host, seconds]) => <Row key={host} check={{ name: host, status: "warn", detail: `This mail server refused several checks. They start again in ${Math.max(1, Math.ceil(seconds / 60))} min.` }} />)}
                </ul>
              </Card>
            )}
            <div className="grid gap-5 lg:grid-cols-5">
              <div className="min-w-0 space-y-5 lg:col-span-3">
                <Card title="Health score" actions={(
                  <Select aria-label="Period" value={days} onChange={event => setQuery({ days: event.target.value })} className="h-8 w-36 text-[13px]">
                    <option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option>
                  </Select>)}>
                  {scored.length > 1 ? <TrendChart points={scored} /> : <p className="py-6 text-center text-[13px] text-muted">{scored.length ? "One run in this period. The trend needs at least two." : "No runs in this period."}</p>}
                </Card>
                {fine.length > 0 && <Card title={attention.length ? "Other checks" : "Checks"} padded={false}><ul className="divide-y divide-line">{fine.map(check => <Row key={check.name} check={check} />)}</ul></Card>}
                {health.mode === "fixture" && (
                  <Card title="Sample addresses" padded={false}>
                    <ul className="divide-y divide-line">{SAMPLES.map(([email, result]) => (
                      <li key={email} className="flex items-center gap-3 px-5 py-2"><span className="w-20 shrink-0"><Badge>{result}</Badge></span><span className="min-w-0 flex-1 break-all text-[13px]">{email}</span><CopyButton value={email} label={`Copy ${email}`} /></li>
                    ))}</ul>
                  </Card>
                )}
              </div>
              <div className="min-w-0 space-y-5 lg:col-span-2">
                {addresses.length > 0 && (
                  <Card title="Checks today" padded={false}>
                    <ul className="divide-y divide-line">
                      {addresses.map(item => (
                        <li key={item.id} className="space-y-1.5 px-5 py-3 text-[13px]">
                          <div className="flex items-baseline justify-between gap-3"><span className="min-w-0 truncate font-medium" title={item.id}>{item.id}</span><span className="shrink-0 tabular-nums text-muted">{number(item.used)} of {number(item.daily_cap)}</span></div>
                          <Progress value={item.used} max={item.daily_cap} />
                          {item.refused > 0 && <p className="text-muted">{number(item.refused)} of {number(item.sessions)} mail servers refused</p>}
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
                <Card title="Changes" padded={false}>
                  {history.data.changes.length ? (
                    <ol className="max-h-96 divide-y divide-line overflow-y-auto">
                      {history.data.changes.map((change, index) => {
                        const [tone, label] = RESULT[change.status] || RESULT.unknown;
                        return <li key={index} className="flex items-start justify-between gap-3 px-5 py-2.5 text-[13px]"><span><span className="font-medium">{checkName(change.name)}</span><span className="block text-muted">{date(change.at)}, was {(RESULT[change.before] || RESULT.unknown)[1].toLowerCase()}</span></span><Badge tone={tone}>{label}</Badge></li>;
                      })}
                    </ol>
                  ) : <p className="px-5 py-6 text-center text-[13px] text-muted">Nothing changed in this period.</p>}
                </Card>
                <Card title="Runs" padded={false}>
                  <div className="max-h-96 overflow-y-auto">
                    <Table rowKey={run => run.id} rows={[...history.data.runs].reverse().slice(0, 100)} empty={<p className="px-5 py-6 text-center text-[13px] text-muted">No runs in this period.</p>}
                      columns={[
                        { key: "at", label: "Time", render: run => <span className="whitespace-nowrap">{date(run.finished_at)}</span> },
                        { key: "score", label: "Score", cellClassName: "tabular-nums", render: run => run.score ?? "—" },
                        { key: "attention", label: "Issues", cellClassName: "tabular-nums" },
                        { key: "trigger", label: "Started", render: run => (run.trigger === "manual" ? "By hand" : "Hourly") },
                      ]} />
                  </div>
                </Card>
              </div>
            </div>
          </>
        )}
      </div>
    </>
  );
}
