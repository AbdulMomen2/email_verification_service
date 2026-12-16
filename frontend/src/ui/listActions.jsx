import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api.js";
import { number } from "../lib/format.js";
import { go } from "../lib/router.js";
import { jobActive, pauseReason } from "../lib/verdict.js";
import { creditsChanged } from "./credits.jsx";
import { Button, Confirm, Dialog, Field, Input, useToast } from "./kit.jsx";

export const listName = job => job.name || job.filename;
export const LIST_STARTED = "oikko:list-started";

// Rename and delete, from the sidebar or from the open list.
export function ListDialogs({ ask, onClose, onChanged, openId }) {
  const toast = useToast();
  async function remove() {
    await api(`/svc/list-jobs/${ask.job.id}`, { method: "DELETE" });
    toast.success("List deleted");
    if (openId === ask.job.id) go("#/jobs");
    onChanged();
  }
  if (!ask) return null;
  return ask.type === "rename"
    ? <Rename job={ask.job} onClose={onClose} onSaved={() => { onClose(); onChanged(); }} />
    : (
      <Confirm open onClose={onClose} onConfirm={remove} confirmLabel="Delete list" title={`Delete “${listName(ask.job)}”?`}>
        <p>All {number(ask.job.processed)} results are removed and can’t be restored.{jobActive(ask.job) && " Rows still being checked are stopped."}</p>
      </Confirm>
    );
}

function Rename({ job, onClose, onSaved }) {
  const [name, setName] = useState(listName(job));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function save(event) {
    event.preventDefault();
    if (!name.trim()) return setError(new Error("Enter a name"));
    setBusy(true);
    try {
      await api(`/svc/list-jobs/${job.id}`, { method: "PATCH", body: { name: name.trim() } });
      onSaved();
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
    return undefined;
  }
  return (
    <Dialog open onClose={onClose} title="Rename list" footer={<><Button onClick={onClose}>Cancel</Button><Button type="submit" form="rename" variant="primary" busy={busy}>Save name</Button></>}>
      <form id="rename" onSubmit={save}><Field label="List name" error={error?.message}>{id => <Input id={id} autoComplete="off" maxLength={160} value={name} onChange={event => { setName(event.target.value); setError(null); }} />}</Field></form>
    </Dialog>
  );
}

// Tells the user when a list ends while they are on another page.
export function ListNotices({ section, openId }) {
  const toast = useToast();
  const known = useRef(new Map());
  const looking = useRef(null);
  looking.current = section === "jobs" ? openId : null;
  const check = useCallback(async () => {
    const jobs = await api("/svc/list-jobs");
    if (known.current.size) creditsChanged();
    for (const job of jobs) {
      const before = known.current.get(job.id);
      const ended = ["queued", "running"].includes(before) && !["queued", "running", "cancelled"].includes(job.status);
      if (ended && job.retry_round <= 1 && looking.current !== job.id) {
        const link = { label: "View list", href: `#/jobs/${job.id}` };
        if (job.status === "paused") toast.error(`“${listName(job)}” stopped: ${pauseReason(job)[0]}`, link);
        else if (job.status === "failed") toast.error(`“${listName(job)}” stopped at ${number(job.processed)} of ${number(job.total)} rows`, link);
        else toast.success(`“${listName(job)}” finished: ${number(job.counts?.valid || 0)} of ${number(job.total)} valid`, link);
      }
      known.current.set(job.id, job.status);
    }
    return jobs.some(job => ["queued", "running"].includes(job.status));
  }, [toast]);
  useEffect(() => {
    let timer;
    let stopped = false;
    // Every few seconds while a list runs, otherwise only when one is started.
    const tick = async () => {
      clearTimeout(timer);
      let again = false;
      try { again = await check(); } catch { again = known.current.size > 0; }
      if (again && !stopped) timer = setTimeout(tick, 5000);
    };
    tick();
    window.addEventListener(LIST_STARTED, tick);
    return () => { stopped = true; clearTimeout(timer); window.removeEventListener(LIST_STARTED, tick); };
  }, [check]);
  return null;
}
