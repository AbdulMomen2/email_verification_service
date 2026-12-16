import { Upload } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "../lib/api.js";
import { COMPANY_FIELD, parseCompany } from "../lib/input.js";
import { setQuery } from "../lib/router.js";
import { Button, ErrorNote, Field, Input, LinkButton, useToast } from "../ui/kit.jsx";
import Lookups from "../ui/Lookups.jsx";
import { SplitPage } from "../ui/Shell.jsx";

export default function Find({ route }) {
  const toast = useToast();
  const [form, setForm] = useState({ name: "", company: "" });
  const [errors, setErrors] = useState({});
  const [error, setError] = useState(null);
  const [running, setRunning] = useState([]);
  const [refresh, setRefresh] = useState(0);
  const nameInput = useRef(null);
  const companyInput = useRef(null);
  const company = parseCompany(form.company);
  const change = key => event => { setForm({ ...form, [key]: event.target.value }); setErrors({ ...errors, [key]: undefined }); };

  async function search(person) {
    const label = `Searching for ${person.full_name || [person.first_name, person.last_name].filter(Boolean).join(" ")}…`;
    setRunning(list => [...list, label]);
    try {
      const { result } = await api("/svc/find", { method: "POST", body: { person } });
      setQuery({ status: "", q: "", page: "", open: result.request_id });
    } finally {
      setRunning(list => list.filter(item => item !== label));
      setRefresh(value => value + 1);
    }
  }

  async function submit(event) {
    event.preventDefault();
    const found = {};
    if (!form.name.trim()) found.name = "Enter the person’s name";
    if (!company) found.company = "Enter the company’s domain, website or name";
    setErrors(found);
    if (found.name) return nameInput.current?.focus();
    if (found.company) return companyInput.current?.focus();
    setError(null);
    try {
      await search({ full_name: form.name.trim(), [company.field]: company.value });
      // The company stays: the next search is often a colleague.
      setForm(current => ({ ...current, name: current.name === form.name ? "" : current.name }));
    } catch (failure) {
      setError(failure);
    }
    return undefined;
  }

  return (
    <SplitPage panelLabel="Find an email" panel={(
      <form onSubmit={submit} noValidate className="space-y-4 p-4">
        <div className="flex h-8 items-center justify-between gap-2">
          <h1 className="text-base font-semibold">Find an email</h1>
          <LinkButton size="sm" variant="ghost" icon={Upload} href="#/jobs/new">Upload list</LinkButton>
        </div>
        <Field label="Full name" error={errors.name}>
          {id => <Input id={id} ref={nameInput} name="person" autoComplete="off" maxLength={200} aria-invalid={Boolean(errors.name)} value={form.name} onChange={change("name")} placeholder="Jane Doe…" />}
        </Field>
        <Field label="Company" error={errors.company}
          hint={!company ? "Domain, website, a work email there, or the name" : company.field === "company" ? "Company name. A domain gives better results." : `${COMPANY_FIELD[company.field]}`}>
          {id => <Input id={id} ref={companyInput} name="company" autoComplete="off" spellCheck={false} maxLength={320} aria-invalid={Boolean(errors.company)} value={form.company} onChange={change("company")} placeholder="acme.com…" />}
        </Field>
        <ErrorNote error={error} />
        <Button type="submit" variant="primary" className="w-full" busy={running.length > 0}>Find email</Button>
      </form>
    )}>
      <Lookups kind="find" route={route} running={running} refresh={refresh}
        onCheck={async item => {
          const { full_name, first_name, last_name, middle_name, alias, domain, website, company: name, email } = item.query;
          try { await search({ full_name, first_name, last_name, middle_name, alias, domain, website, company: name, email }); } catch (failure) { toast.error(failure.message); }
        }} />
    </SplitPage>
  );
}
