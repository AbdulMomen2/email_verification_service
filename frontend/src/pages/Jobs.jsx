import { ArrowUpDown, Download, EllipsisVertical, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, download } from "../lib/api.js";
import { ago } from "../lib/format.js";
import { jobActive, jobPaused, jobSummary } from "../lib/verdict.js";
import { cx, Empty, ErrorNote, Input, LinkButton, Menu, Progress, Skeleton, useLoad, useSetting, useToast } from "../ui/kit.jsx";
import { SplitPage } from "../ui/Shell.jsx";
import { ListDialogs, listName } from "../ui/listActions.jsx";
import Job from "./Job.jsx";
import NewList from "./NewList.jsx";

const ORDER = {
  newest: ["Newest first", (a, b) => b.created_at.localeCompare(a.created_at)],
  name: ["Name", (a, b) => listName(a).localeCompare(listName(b), undefined, { numeric: true })],
  size: ["Most rows", (a, b) => b.total - a.total],
  active: ["In progress first", (a, b) => jobActive(b) - jobActive(a) || b.created_at.localeCompare(a.created_at)],
};
const DOT = { running: "bg-sky-500", queued: "bg-sky-500", retry_wait: "bg-amber-500", paused: "bg-amber-500", failed: "bg-rose-500", completed: "bg-emerald-500" };

export default function Jobs({ route }) {
  const { data, error, loading, reload } = useLoad(() => api("/svc/list-jobs"), [], { poll: jobs => jobs?.some(job => jobActive(job) || jobPaused(job)) });
  const toast = useToast();
  const [term, setTerm] = useState("");
  const [order, setOrder] = useSetting("list-order", "newest");
  const [ask, setAsk] = useState(null);
  const creating = route.id === "new" || (!route.id && data?.length === 0);
  const id = creating ? null : route.id || data?.[0]?.id;
  const shown = (data || []).filter(job => listName(job).toLowerCase().includes(term.trim().toLowerCase())).sort((ORDER[order] || ORDER.newest)[1]);

  const panel = (
    <div className="flex max-h-72 min-h-0 flex-1 flex-col px-4 pb-4 lg:max-h-none">
      {data?.length > 0 && (
        <div className="flex shrink-0 items-center gap-1">
          <Input type="search" aria-label="Search lists" placeholder="Search lists…" autoComplete="off" value={term} onChange={event => setTerm(event.target.value)} />
          <Menu iconOnly icon={ArrowUpDown} label={`Sort lists: ${(ORDER[order] || ORDER.newest)[0]}`} items={Object.entries(ORDER).map(([key, [label]]) => ({ label, onSelect: () => setOrder(key) }))} />
        </div>
      )}
      <div className="-mx-2 mt-3 min-h-0 flex-1 overflow-y-auto">
        {error && <div className="px-2 pb-2"><ErrorNote error={error} onRetry={reload} /></div>}
        {!data && loading && <Skeleton rows={4} />}
        {data?.length > 0 && !shown.length && <p className="px-2 py-3 text-[13px] text-muted">No list has that name.</p>}
        <ul className="space-y-0.5">
          {shown.map(job => (
            <li key={job.id} className="group/list relative">
              <a href={`#/jobs/${job.id}`} aria-current={id === job.id ? "page" : undefined}
                className={cx("block rounded-lg px-2.5 py-2 transition-colors", id === job.id ? "bg-raised" : "hover:bg-raised/60")}>
                <span className="flex items-center gap-2">
                  <span className={cx("size-2 shrink-0 rounded-full", DOT[job.status] || "bg-slate-400")} aria-hidden="true" />
                  <span className="truncate pr-6 text-sm font-medium">{listName(job)}</span>
                </span>
                <span className="mt-0.5 flex justify-between gap-2 pl-4 text-xs text-muted"><span className="truncate">{jobSummary(job)}</span><span className="shrink-0">{ago(job.created_at)}</span></span>
                {job.status === "running" && <span className="mt-1.5 block pl-4"><Progress value={job.processed} max={job.total} /></span>}
              </a>
              <div className="absolute right-1 top-1 lg:opacity-0 lg:focus-within:opacity-100 lg:group-hover/list:opacity-100">
                <Menu iconOnly icon={EllipsisVertical} label={`Actions for ${listName(job)}`} items={[
                  { label: "Rename", icon: Pencil, onSelect: () => setAsk({ type: "rename", job }) },
                  job.processed > 0 && { label: "Export all results", icon: Download, onSelect: () => download(`/svc/list-jobs/${job.id}/export`, "oikko.csv").catch(failure => toast.error(failure.message)) },
                  { label: "Delete list", icon: Trash2, danger: true, onSelect: () => setAsk({ type: "delete", job }) },
                ]} />
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );

  return (
    <SplitPage title="Lists" action={<LinkButton size="sm" icon={Plus} href="#/jobs/new">New list</LinkButton>} panel={panel}>
      {creating ? <NewList onCreated={reload} canCancel={data?.length > 0} /> : id ? <Job key={id} id={id} route={route} stamp={data?.find(job => job.id === id)?.name} onListChange={reload} onAsk={setAsk} /> : data ? <Empty title="No lists yet" /> : null}
      <ListDialogs ask={ask} openId={id} onClose={() => setAsk(null)} onChanged={reload} />
    </SplitPage>
  );
}
