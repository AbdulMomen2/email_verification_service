import { Eye, EyeOff } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api.js";
import { Button, ErrorNote, Field, IconButton, Input } from "../ui/kit.jsx";
import { sendRequest } from "../lib/access.js";


function check(form, signup) {
  const errors = {};
  if (signup && !form.name.trim()) errors.name = "Enter your name";
  if (signup && !form.workspace.trim()) errors.workspace = "Enter a workspace name";
  if (!/^\S+@\S+\.\S+$/.test(form.email.trim())) errors.email = "Enter an email address, like name@company.com";
  if (!form.password) errors.password = "Enter your password";
  else if (signup && form.password.length < 10) errors.password = `Use at least 10 characters (${form.password.length} now)`;
  return errors;
}

export default function Auth({ onSignedIn, expired, failed, signup: startWithSignup = false, email: startEmail = "" }) {
  const [signup, setSignup] = useState(startWithSignup);
  const [form, setForm] = useState({ name: "", workspace: "", email: startEmail, password: "" });
  const [visible, setVisible] = useState(false);
  const [errors, setErrors] = useState({});
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState("");
  const [askError, setAskError] = useState("");
  async function askInvite() {
    setAskError("");
    try {
      await sendRequest({ email: form.email, note: `Tried to sign up for ${form.workspace.trim()}` });
      setAsked(form.email.trim());
    } catch (failure) {
      setAskError(failure.message);
    }
  }
  const bind = key => ({
    name: key, value: form[key], "aria-invalid": Boolean(errors[key]),
    onChange: event => { setForm({ ...form, [key]: event.target.value }); setErrors({ ...errors, [key]: undefined }); },
  });

  async function submit(event) {
    event.preventDefault();
    const found = check(form, signup);
    setErrors(found);
    const first = Object.keys(found)[0];
    if (first) return event.currentTarget.elements[first]?.focus();
    setBusy(true);
    setError(null);
    try {
      const account = { email: form.email.trim(), password: form.password };
      if (signup) await api("/auth/signup", { method: "POST", body: { ...account, name: form.name.trim(), workspace: form.workspace.trim() } });
      else await api("/auth/login", { method: "POST", body: account });
      await onSignedIn();
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
    return undefined;
  }

  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-4 bg-panel px-4 py-10">
      <form onSubmit={submit} noValidate className="w-full max-w-sm space-y-4 rounded-xl border border-line bg-canvas p-6">
        <div className="flex items-center gap-2.5">
          <span className="flex size-8 items-center justify-center rounded-lg bg-brand-600 font-bold text-white" aria-hidden="true">O</span>
          <h1 className="text-lg font-semibold">{signup ? "Create a workspace" : "Sign in to Oikko"}</h1>
        </div>
        {expired && !signup && !error && <p role="status" className="text-sm text-muted">Your session ended. Sign in again to continue where you were.</p>}
        {signup && (
          <>
            <Field label="Your name" error={errors.name}>{id => <Input id={id} autoComplete="name" {...bind("name")} />}</Field>
            <Field label="Workspace name" error={errors.workspace}>{id => <Input id={id} autoComplete="organization" {...bind("workspace")} />}</Field>
          </>
        )}
        <Field label="Email" error={errors.email}>{id => <Input id={id} type="email" autoComplete="email" spellCheck={false} {...bind("email")} />}</Field>
        <Field label="Password" hint={signup ? "At least 10 characters" : undefined} error={errors.password}>
          {id => (
            <div className="relative">
              <Input id={id} type={visible ? "text" : "password"} autoComplete={signup ? "new-password" : "current-password"} className="pr-10" {...bind("password")} />
              <IconButton label={visible ? "Hide password" : "Show password"} icon={visible ? EyeOff : Eye} className="absolute right-0.5 top-0.5" onClick={() => setVisible(!visible)} />
            </div>
          )}
        </Field>
        <ErrorNote error={error || failed} />
        {signup && error?.status === 403 && (asked === form.email.trim()
          ? <p role="status" className="text-sm text-muted">Request sent. We’ll write to <span className="break-all">{asked}</span> when you’re invited.</p>
          : <p className="text-sm text-muted">Oikko is invite-only for now.{" "}
              <button type="button" className="font-medium text-link hover:underline" onClick={askInvite}>Request an invite for this address</button>
              {askError && <span className="mt-1 block text-rose-700 dark:text-rose-300" role="alert">{askError}</span>}</p>)}
        <Button type="submit" variant="primary" busy={busy} className="w-full">{signup ? "Create workspace" : "Sign in"}</Button>
        <p className="text-center text-sm text-muted">
          {signup ? "Already have an account?" : "No account yet?"}{" "}
          <button type="button" className="font-medium text-link hover:underline" onClick={() => { setSignup(!signup); setError(null); setErrors({}); }}>{signup ? "Sign in" : "Create a workspace"}</button>
        </p>
      </form>
      <a href="#/" className="text-sm text-muted hover:text-ink hover:underline">Back to the Oikko home page</a>
    </main>
  );
}
