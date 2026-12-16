import { Plus } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api.js";
import { ago } from "../lib/format.js";
import { jobActive, jobSummary } from "../lib/verdict.js";
import { cx, Empty, ErrorNote, Input, LinkButton, Progress, Skeleton, useLoad } from "../ui/kit.jsx";
import { SplitPage } from "../ui/Shell.jsx";
import Job from "./Job.jsx";
import NewList from "./NewList.jsx";

const DOT = { running: "bg-sky-500", queued: "bg-sky-500", retry_wait: "bg-amber-500", failed: "bg-rose-500", completed: "bg-emerald-500" };

export default function Jobs({ route }) {
  const { data, error, loading, reload } = useLoad(() => api("/svc/list-jobs"), [], { poll: jobs => jobs?.some(jobActive) });
  const [term, setTerm] = useState("");
  const creating = route.id === "new" || (!route.id && data?.length === 0);
  const id = creating ? null : route.id || data?.[0]?.id;
  const shown = (data || []).filter(job => (job.name || job.filename).toLowerCase().includes(term.trim().toLowerCase()));

  const panel = (
    <div className="flex max-h-72 flex-col p-4 lg:h-full lg:max-h-none">
      <div className="flex h-8 shrink-0 items-center justify-between gap-2">
        <h1 className="text-base font-semibold">Lists</h1>
        <LinkButton size="sm" icon={Plus} href="#/jobs/new">New list</LinkButton>
      </div>
      {data?.length > 0 && <Input type="search" aria-label="Search lists" placeholder="Search lists…" autoComplete="off" value={term} onChange={event => setTerm(event.target.value)} className="mt-4 shrink-0" />}
      <div className="-mx-2 mt-3 min-h-0 flex-1 overflow-y-auto">
        {error && <div className="px-2 pb-2"><ErrorNote error={error} onRetry={reload} /></div>}
        {!data && loading && <Skeleton rows={4} />}
        {data?.length > 0 && !shown.length && <p className="px-2 py-3 text-[13px] text-muted">No list has that name.</p>}
        <ul className="space-y-0.5">
          {shown.map(job => (
            <li key={job.id}>
              <a href={`#/jobs/${job.id}`} aria-current={id === job.id ? "page" : undefined}
                className={cx("block rounded-lg px-2.5 py-2 transition-colors", id === job.id ? "bg-raised" : "hover:bg-raised/60")}>
                <span className="flex items-center gap-2">
                  <span className={cx("size-2 shrink-0 rounded-full", DOT[job.status] || "bg-slate-400")} aria-hidden="true" />
                  <span className="truncate text-sm font-medium">{job.name || job.filename}</span>
                </span>
                <span className="mt-0.5 flex justify-between gap-2 pl-4 text-xs text-muted"><span className="truncate">{jobSummary(job)}</span><span className="shrink-0">{ago(job.created_at)}</span></span>
                {job.status === "running" && <span className="mt-1.5 block pl-4"><Progress value={job.processed} max={job.total} /></span>}
              </a>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );

  return (
    <SplitPage panelLabel="Lists" panel={panel}>
      {creating ? <NewList onCreated={reload} canCancel={data?.length > 0} /> : id ? <Job key={id} id={id} route={route} onListChange={reload} /> : data ? <Empty title="No lists yet" /> : null}
    </SplitPage>
  );
}
