import { OUTCOME_TONE, statusMeta, stepLabel, subStatus } from "../lib/verdict.js";
import { Badge, cx } from "./kit.jsx";

const DOT = {
  green: "bg-emerald-500",
  red: "bg-rose-500",
  amber: "bg-amber-500",
  blue: "bg-sky-500",
  slate: "bg-slate-400",
};

export function StatusBadge({ status, title }) {
  const meta = statusMeta(status);
  return <Badge tone={meta.tone} title={title || meta.help}>{meta.label}</Badge>;
}

export function Confidence({ value }) {
  if (value === null || value === undefined) return <span className="text-xs text-slate-400">—</span>;
  const tone = value >= 85 ? "bg-emerald-500" : value >= 50 ? "bg-amber-500" : "bg-rose-500";
  return (
    <span className="inline-flex items-center gap-2 text-xs tabular-nums text-slate-600 dark:text-slate-300" title="Confidence the address receives mail">
      <span className="h-1.5 w-12 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700">
        <span className={cx("block h-full rounded-full", tone)} style={{ width: `${value}%` }} />
      </span>
      {value}
    </span>
  );
}

// The evidence trail: every check the engine ran, in order, with its outcome.
export function StepTimeline({ steps = [] }) {
  if (!steps.length) return <p className="text-sm text-slate-500">No steps recorded.</p>;
  return (
    <ol className="relative space-y-3 border-l border-slate-200 pl-5 dark:border-slate-700">
      {steps.map((step, index) => {
        const tone = OUTCOME_TONE[step.outcome] || "slate";
        return (
          <li key={`${step.name}-${index}`} className="relative">
            <span className={cx("absolute -left-[1.6rem] top-1 size-2.5 rounded-full ring-4 ring-white dark:ring-slate-900", DOT[tone])} />
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-sm font-medium text-slate-900 dark:text-white">{stepLabel(step.name)}</span>
              <Badge tone={tone}>{step.outcome}</Badge>
              {step.ms > 0 && <span className="text-xs tabular-nums text-slate-400">{step.ms} ms</span>}
            </div>
            {step.detail && <p className="mt-0.5 break-words text-sm text-slate-600 dark:text-slate-300">{step.detail}</p>}
          </li>
        );
      })}
    </ol>
  );
}

export function VerifyFacts({ result }) {
  const flags = [
    result.free_provider && "free provider",
    result.role && "role address",
    result.disposable && "disposable",
    result.is_catch_all === true && "accept-all domain",
    result.from_cache && "from cache",
    result.final === false && "retry pending",
  ].filter(Boolean);
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
      <span>{subStatus(result.sub_status)}</span>
      {result.provider_class && <span>· {result.provider_class.replaceAll("_", " ")}</span>}
      {result.mx_host && <span>· {result.mx_host}</span>}
      {result.smtp_code && <span>· SMTP {result.smtp_code}</span>}
      {flags.map(flag => <Badge key={flag}>{flag}</Badge>)}
      {result.did_you_mean && <Badge tone="blue">did you mean {result.did_you_mean}</Badge>}
    </div>
  );
}

export function CandidateTable({ candidates = [] }) {
  if (!candidates.length) return null;
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
            <th className="py-1.5 pr-4">Candidate</th><th className="py-1.5 pr-4">Pattern</th>
            <th className="py-1.5 pr-4">Why</th><th className="py-1.5 pr-4">Result</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {candidates.map(candidate => (
            <tr key={candidate.email}>
              <td className="py-1.5 pr-4 font-mono text-xs">{candidate.email}</td>
              <td className="py-1.5 pr-4 text-xs">{candidate.pattern}</td>
              <td className="py-1.5 pr-4 text-xs">{candidate.source?.replaceAll("_", " ")}</td>
              <td className="py-1.5 pr-4"><StatusBadge status={candidate.status} title={subStatus(candidate.sub_status)} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Live-probing state banner shown on the Verify and Find pages.
export function ProbeBanner({ health }) {
  if (!health) return null;
  if (health.mode === "offline") {
    return (
      <div className="mb-5 rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-500/30">
        <strong>Live mailbox probing is off.</strong> Syntax, domain and DNS checks run, but results stop before the SMTP check and end as unknown.
        Set <code>OIKKO_PROBE_HELO</code> and <code>OIKKO_PROBE_MAIL_FROM</code> and restart. <a className="underline" href="#/health">Probe health</a>
      </div>
    );
  }
  if (health.mode === "fixture") {
    return <div className="mb-5 rounded-xl bg-sky-50 px-4 py-3 text-sm text-sky-900 ring-1 ring-sky-200 dark:bg-sky-500/10 dark:text-sky-200 dark:ring-sky-500/30"><strong>Demo mode.</strong> Probes go to the built-in test mail server (try <code>known@fixture.example.org</code> or Jane Doe at <code>fixture.example.org</code>).</div>;
  }
  if (!health.ready) {
    return <div className="mb-5 rounded-xl bg-rose-50 px-4 py-3 text-sm text-rose-900 ring-1 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-200 dark:ring-rose-500/30"><strong>Live probing has a problem.</strong> {health.summary} <a className="underline" href="#/health">Details</a></div>;
  }
  return null;
}
