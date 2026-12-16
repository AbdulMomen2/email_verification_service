import { BlobSpeech, JellyBlobMascot } from "feral-blob";
import { useState } from "react";
import { api } from "../lib/api.js";
import { Button, ErrorNote, Field, Input } from "../ui/kit.jsx";

export default function Auth({ onSignedIn }) {
  const [mode, setMode] = useState("login");
  const [form, setForm] = useState({ name: "", workspace: "", email: "", password: "" });
  const [focus, setFocus] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = key => event => setForm(current => ({ ...current, [key]: event.target.value }));
  const signup = mode === "signup";

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (signup) await api("/auth/signup", { method: "POST", body: form });
      else await api("/auth/login", { method: "POST", body: { email: form.email, password: form.password } });
      await onSignedIn();
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  const mood = error ? "sad" : focus === "password" ? "password" : busy ? "hmm" : focus ? "curious" : "wave";
  const focusProps = key => ({ onFocus: () => setFocus(key), onBlur: () => setFocus(null) });
  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="hidden flex-col items-center justify-center bg-gradient-to-br from-brand-600 via-brand-700 to-indigo-900 p-12 text-white lg:flex">
        <div className="size-56" style={{ "--jelly-body-mid": "#b9a5ff", "--jelly-outline": "#4a23a3" }}>
          <JellyBlobMascot mood={mood} gaze={focus === "email" ? { x: 18, y: 6 } : { x: 0, y: 0 }} nod={busy} />
        </div>
        <BlobSpeech mood={mood} messages={{
          wave: "Hi! Ready to clean a list?", curious: "Go on…", password: "I'm not looking!",
          hmm: "Checking…", sad: "That didn't work. Try again?",
        }} />
        <h2 className="mt-8 max-w-md text-center font-display text-3xl font-semibold">Send only to addresses you can stand behind.</h2>
        <p className="mt-3 max-w-md text-center text-brand-100">Upload prospect lists, import verifier results, keep suppression current and release campaign waves with a full audit trail.</p>
      </div>
      <div className="flex items-center justify-center px-6 py-12">
        <form onSubmit={submit} className="w-full max-w-sm space-y-5">
          <div className="size-20 lg:hidden"><JellyBlobMascot mood={mood} eyeStyle="v2" /></div>
          <div>
            <h1 className="font-display text-2xl font-semibold">{signup ? "Create your workspace" : "Welcome back"}</h1>
            <p className="mt-1 text-sm text-slate-500">{signup ? "One workspace holds your lists, suppression and campaigns." : "Sign in to your Oikko workspace."}</p>
          </div>
          {signup && (
            <>
              <Field label="Your name">{id => <Input id={id} required autoComplete="name" value={form.name} onChange={set("name")} {...focusProps("name")} />}</Field>
              <Field label="Workspace name" hint="Usually your company name.">{id => <Input id={id} required value={form.workspace} onChange={set("workspace")} {...focusProps("workspace")} />}</Field>
            </>
          )}
          <Field label="Email">{id => <Input id={id} type="email" required autoComplete="email" value={form.email} onChange={set("email")} {...focusProps("email")} />}</Field>
          <Field label="Password" hint={signup ? "At least 10 characters." : undefined}>
            {id => <Input id={id} type="password" required minLength={signup ? 10 : undefined} autoComplete={signup ? "new-password" : "current-password"} value={form.password} onChange={set("password")} {...focusProps("password")} />}
          </Field>
          <ErrorNote error={error} />
          <Button type="submit" variant="primary" busy={busy} className="w-full">{signup ? "Create workspace" : "Sign in"}</Button>
          <p className="text-center text-sm text-slate-500">
            {signup ? "Already have an account?" : "New to Oikko?"}{" "}
            <button type="button" className="font-medium text-brand-600 hover:underline dark:text-brand-300" onClick={() => { setMode(signup ? "login" : "signup"); setError(null); }}>
              {signup ? "Sign in" : "Create a workspace"}
            </button>
          </p>
        </form>
      </div>
    </div>
  );
}
