import { Upload } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "../lib/api.js";
import { number } from "../lib/format.js";
import { handOff } from "../lib/handoff.js";
import { parseEmails } from "../lib/input.js";
import { go, setQuery } from "../lib/router.js";
import { Button, ErrorNote, Field, LinkButton, Textarea, useToast } from "../ui/kit.jsx";
import Lookups from "../ui/Lookups.jsx";
import { SplitPage } from "../ui/Shell.jsx";

const MAX = 100; // per request; more than this becomes a list

export default function Verify({ route }) {
  const toast = useToast();
  const [text, setText] = useState("");
  const [preSend, setPreSend] = useState(false);
  const [problem, setProblem] = useState("");
  const [error, setError] = useState(null);
  const [running, setRunning] = useState([]);
  const [refresh, setRefresh] = useState(0);
  const input = useRef(null);
  const { emails, duplicates, ignored } = parseEmails(text);
  const asList = emails.length > MAX;

  async function check(targets, options) {
    const label = targets.length === 1 ? `Checking ${targets[0]}…` : `Checking ${number(targets.length)} emails…`;
    setRunning(list => [...list, label]);
    try {
      const body = await api("/svc/verify", { method: "POST", body: { ...(targets.length === 1 ? { email: targets[0] } : { emails: targets }), ...options } });
      setQuery({ status: "", q: "", page: "", open: body.result ? body.result.request_id : "" });
      if (body.results) toast.success(`${number(body.results.length)} emails checked, ${number(body.results.filter(result => result.status === "valid").length)} valid`);
      return true;
    } finally {
      setRunning(list => list.filter(item => item !== label));
      setRefresh(value => value + 1);
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (!emails.length) {
      setProblem(text.trim() ? "None of this looks like an email address" : "Enter at least one email address");
      input.current?.focus();
      return;
    }
    if (asList) {
      handOff({ text: emails.join("\n"), name: "Pasted emails" });
      go("#/jobs/new");
      return;
    }
    setError(null);
    try {
      await check(emails, { pre_send: preSend });
      setText(current => (current === text ? "" : current)); // keep anything typed meanwhile
    } catch (failure) {
      setError(failure);
    }
  }

  const summary = [
    `${number(emails.length)} ${emails.length === 1 ? "address" : "addresses"}`,
    duplicates > 0 && `${number(duplicates)} repeated`,
    ignored > 0 && `${number(ignored)} without @ skipped`,
  ].filter(Boolean).join(", ");

  return (
    <SplitPage panelLabel="Verify emails" panel={(
      <form onSubmit={submit} noValidate className="space-y-4 p-4">
        <div className="flex h-8 items-center justify-between gap-2">
          <h1 className="text-base font-semibold">Verify emails</h1>
          <LinkButton size="sm" variant="ghost" icon={Upload} href="#/jobs/new">Upload list</LinkButton>
        </div>
        <Field label="Email addresses" hint={text.trim() ? summary : "One per line, or separated by commas"} error={problem}>
          {id => <Textarea id={id} ref={input} name="emails" rows={7} autoComplete="off" spellCheck={false} aria-invalid={Boolean(problem)} value={text}
            onChange={event => { setText(event.target.value); setProblem(""); }}
            onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) event.currentTarget.form.requestSubmit(); }}
            placeholder="jane.doe@acme.com…" />}
        </Field>
        {!asList && (
          <label className="flex cursor-pointer items-start gap-2.5 text-[13px]">
            <input type="checkbox" className="mt-0.5 size-4 accent-brand-600" checked={preSend} onChange={event => setPreSend(event.target.checked)} />
            <span>Recheck saved answers<span className="block text-muted">Asks the mail server again if the answer is over 7 days old.</span></span>
          </label>
        )}
        {asList && <p className="text-[13px] text-muted">Over {MAX} addresses are checked as a list, which runs in the background.</p>}
        <ErrorNote error={error} />
        <Button type="submit" variant="primary" className="w-full" busy={running.length > 0}>
          {asList ? `Create list of ${number(emails.length)}` : emails.length > 1 ? `Verify ${number(emails.length)} emails` : "Verify email"}
        </Button>
      </form>
    )}>
      <Lookups kind="verify" route={route} running={running} refresh={refresh}
        onCheck={async (item, changes) => {
          try { await check([changes?.email || item.query?.email || item.result.email], { max_age_days: 0 }); } catch (failure) { toast.error(failure.message); }
        }} />
    </SplitPage>
  );
}
