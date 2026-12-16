import { RefreshCw } from "lucide-react";
import { date } from "../lib/format.js";
import { providerLabel } from "../lib/verdict.js";
import { useHealth } from "../ui/connection.jsx";
import { Badge, Button, Card, CopyButton, ErrorNote, Loading, PageHeader } from "../ui/kit.jsx";

const RESULT = { pass: ["green", "Passed"], warn: ["amber", "Warning"], fail: ["red", "Failed"], unknown: ["slate", "Unknown"] };
const MODE = {
  live: "Mailbox checks connect to real mail servers from this server.",
  fixture: "Mailbox checks go to a sample server on this computer. Only the sample addresses below give real answers.",
  offline: "Mailbox checks are off because this server has no probe identity. Syntax and domain checks still run.",
};
const CHECKS = { mode: "Mode", port25: "Outbound port 25", port_25: "Outbound port 25", ptr: "Reverse DNS", identity: "Probe identity", helo: "Probe host name", mail_from: "Probe sender address", public_ip: "Public IP address" };
const CANARY = { ok: "Working", drifted: "Not reliable", no_answer: "No answer", misconfigured: "Setup error" };
const SAMPLES = [["known@fixture.example.org", "Valid"], ["nobody@fixture.example.org", "Invalid"], ["anyone@catchall.example.org", "Risky"], ["greylist@fixture.example.org", "Retried"]];

const checkName = name => CHECKS[name] || (name.startsWith("dnsbl:") ? `Blocklist ${name.slice(6)}` : name.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()));

function Row({ tone, badge, title, detail, action }) {
  return (
    <li className="flex items-start gap-3 px-5 py-3">
      <span className="w-24 shrink-0"><Badge tone={tone}>{badge}</Badge></span>
      <div className="min-w-0 flex-1"><p className="break-all text-sm font-medium">{title}</p>{detail && <p className="break-words text-[13px] text-muted">{detail}</p>}</div>
      {action}
    </li>
  );
}

export default function Health() {
  const { health, error, reload } = useHealth();
  return (
    <>
      <PageHeader title="System status" actions={<Button icon={RefreshCw} onClick={reload}>Check now</Button>} />
      <ErrorNote error={error} onRetry={reload} />
      {!health ? !error && <Loading label="Checking…" /> : (
        <div className="space-y-5">
          <Card title="Mailbox checks" subtitle={MODE[health.mode]} padded={false}>
            <ul className="divide-y divide-line">
              {health.checks.map(check => { const [tone, badge] = RESULT[check.status] || RESULT.unknown; return <Row key={check.name} tone={tone} badge={badge} title={checkName(check.name)} detail={check.detail} />; })}
              {Object.entries(health.open_circuits || {}).map(([host, seconds]) => <Row key={host} tone="amber" badge="Paused" title={host} detail={`This mail server refused several checks. They start again in ${Math.max(1, Math.ceil(seconds / 60))} min.`} />)}
            </ul>
          </Card>
          {health.canaries?.length > 0 && (
            <Card title="Provider accuracy" subtitle="Known addresses are checked every hour. While a provider’s answers are wrong, its results are marked unknown." padded={false}>
              <ul className="divide-y divide-line">
                {health.canaries.map(canary => <Row key={canary.provider} tone={!canary.trusted ? "red" : canary.status === "ok" ? "green" : "amber"} badge={canary.trusted ? CANARY[canary.status] || canary.status : "Not reliable"}
                  title={providerLabel(canary.provider)} detail={`Checked ${date(canary.checked_at)}. ${canary.detail.replace(/^./, c => c.toUpperCase())}`} />)}
              </ul>
            </Card>
          )}
          {health.mode === "fixture" && (
            <Card title="Sample addresses" padded={false}>
              <ul className="divide-y divide-line">{SAMPLES.map(([email, result]) => <Row key={email} tone="slate" badge={result} title={email} action={<CopyButton value={email} label={`Copy ${email}`} />} />)}</ul>
            </Card>
          )}
        </div>
      )}
    </>
  );
}
