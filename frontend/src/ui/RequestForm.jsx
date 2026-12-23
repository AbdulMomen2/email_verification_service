import { Check } from "lucide-react";
import { useState } from "react";
import { sendRequest } from "../lib/access.js";

// One email box and a button. The request is stored on the server and answered by a person;
// the honeypot field stays empty for people and is filled by bots.
export default function RequestForm({ kind = "access", note = "", id, label = "Request access", hint, done, initialEmail = "", size = "lg" }) {
  const [email, setEmail] = useState(initialEmail);
  const [website, setWebsite] = useState("");
  const [state, setState] = useState("idle");
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    setState("busy");
    setError("");
    try {
      await sendRequest({ kind, email, note, website });
      setState("sent");
    } catch (failure) {
      setError(failure.message);
      setState("idle");
    }
  }

  if (state === "sent") {
    return (
      <p role="status" className={`flex items-start gap-2 rounded-xl bg-emerald-50 px-4 py-3 text-left text-emerald-900 ring-1 ring-emerald-200 ${size === "lg" ? "mx-auto mt-8 max-w-[520px] text-[15px]" : "text-sm"}`}>
        <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{done || <>Thanks. We’ll write to <b className="font-semibold">{email.trim()}</b> when your workspace is ready.</>}</span>
      </p>
    );
  }
  const large = size === "lg";
  return (
    <>
      <form onSubmit={submit} className={`flex w-full items-center gap-2 rounded-xl border border-slate-400 bg-white p-1.5 focus-within:border-slate-700 focus-within:ring-2 focus-within:ring-brand-200 ${large ? "mx-auto mt-8 max-w-[520px]" : ""}`}>
        <label htmlFor={id} className="sr-only">Work email</label>
        <input id={id} name="email" type="email" required autoComplete="email" spellCheck={false} placeholder="Work email…" value={email}
          onChange={event => { setEmail(event.target.value); setError(""); }} aria-invalid={Boolean(error)} aria-describedby={error ? `${id}-error` : undefined}
          className={`ring-inside min-w-0 flex-1 bg-transparent px-3 text-slate-900 outline-none placeholder:text-slate-500 ${large ? "py-2.5 text-base" : "py-2 text-[15px]"}`} />
        <input name="website" tabIndex={-1} autoComplete="off" aria-hidden="true" value={website} onChange={event => setWebsite(event.target.value)} className="hidden" />
        <button type="submit" disabled={state === "busy"} className={`shrink-0 rounded-[10px] bg-slate-950 font-semibold text-white hover:bg-slate-800 disabled:opacity-70 ${large ? "px-5 py-2.5 text-[15px]" : "px-4 py-2 text-sm"}`}>
          {state === "busy" ? "Sending…" : label}
        </button>
      </form>
      {error
        ? <p id={`${id}-error`} role="alert" className={`mt-3 text-sm text-rose-700 ${large ? "" : "text-left"}`}>{error}</p>
        : hint && <p className={`mt-3 text-sm text-slate-500 ${large ? "" : "text-left"}`}>{hint}</p>}
    </>
  );
}
