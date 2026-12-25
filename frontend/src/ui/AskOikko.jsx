import { Clock, FileSpreadsheet, Lock, MessageCircleQuestionMark, Search, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { bestMatch } from "../lib/ask.js";
import { Brand } from "./brands.jsx";
import RequestForm from "./RequestForm.jsx";

// Answers to the questions customers ask, each with a picture that shows the answer.
// It matches words in the question against this list; nothing is sent anywhere, and a
// question it cannot answer goes to a person, who answers by email.

function Chip({ tone, children }) {
  const tones = {
    valid: "bg-emerald-50 text-emerald-700 ring-emerald-200",
    risky: "bg-amber-50 text-amber-800 ring-amber-200",
    unknown: "bg-slate-100 text-slate-700 ring-slate-200",
    invalid: "bg-rose-50 text-rose-700 ring-rose-200",
  };
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-semibold ring-1 ${tones[tone]}`}>{children}</span>;
}

function Shot({ name, alt }) {
  return <img src={`/shots/${name}.webp`} alt={alt} loading="lazy" className="max-h-56 w-full rounded-lg object-cover object-left-top ring-1 ring-slate-200" />;
}

const Handshake = () => (
  <div className="space-y-2 rounded-lg bg-slate-950 p-4 font-mono text-[12.5px] leading-relaxed text-slate-200">
    <p><span className="text-slate-500">Oikko</span> HELO our checking server</p>
    <p><span className="text-slate-500">Oikko</span> RCPT TO: made-up-x7q2@acme.com</p>
    <p><span className="text-rose-300">Server 550</span> no such mailbox, so it answers honestly</p>
    <p><span className="text-slate-500">Oikko</span> RCPT TO: priya.nair@acme.com</p>
    <p><span className="text-emerald-300">Server 250</span> mailbox exists</p>
    <p><span className="text-slate-500">Oikko</span> QUIT, before any message is sent</p>
  </div>
);

const Credits = () => (
  <div className="grid grid-cols-3 gap-2 text-center">
    {[["100", "free to start"], ["1", "per verified email"], ["0", "for anything else"]].map(([n, t]) => (
      <div key={t} className="rounded-lg bg-slate-50 p-3 ring-1 ring-slate-200"><p className="text-2xl font-semibold tabular-nums text-slate-950">{n}</p><p className="text-xs text-slate-600">{t}</p></div>
    ))}
  </div>
);

const Answers = () => (
  <div className="space-y-2 text-sm">
    {[["valid", "Valid", "The server confirmed the mailbox"], ["risky", "Risky", "Accepts every address, role inbox or throwaway domain"], ["unknown", "Unknown", "No clear answer yet; retried for you"], ["invalid", "Invalid", "The mailbox or domain cannot receive mail"]].map(([tone, label, text]) => (
      <p key={tone} className="flex items-center gap-3"><span className="w-20 shrink-0"><Chip tone={tone}>{label}</Chip></span><span className="text-slate-700">{text}</span></p>
    ))}
  </div>
);

const Agents = () => (
  <div className="flex flex-wrap gap-2">
    {[["claude", "Claude"], ["cursor", "Cursor"], ["windsurf", "Windsurf"], ["gemini", "Gemini CLI"], ["n8n", "n8n"], ["meta", "Meta Muse"]].map(([key, name]) => (
      <span key={name} className="flex items-center gap-2 rounded-lg bg-white px-3 py-2 text-sm font-medium text-slate-800 ring-1 ring-slate-200"><Brand name={key} className="size-4" />{name}</span>
    ))}
  </div>
);

const Files = () => (
  <div className="space-y-3">
    <div className="flex flex-wrap gap-2">{["CSV", "TSV", "Excel .xlsx", "JSON", "Up to 64 MB"].map(t => <span key={t} className="flex items-center gap-1.5 rounded-lg bg-slate-50 px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200"><FileSpreadsheet className="size-4 text-emerald-700" aria-hidden="true" />{t}</span>)}</div>
    <Shot name="mapping" alt="Oikko detects the columns of an uploaded list" />
  </div>
);

export const QUESTIONS = [
  { id: "send", q: "Do you send an email to check an address?", keys: "send sent email message spam bounce reputation inbox deliver smtp contact", a: "No. Oikko asks the company’s mail server whether the mailbox exists and hangs up before any message is sent. It tests a made-up address first, so a server that says yes to everything is caught.", Visual: Handshake },
  { id: "cost", q: "What does it cost?", keys: "cost costs price prices pricing expensive credit credits pay paid charge charged free plan plans package money cheap budget", a: "Every new workspace gets 100 free credits. A verified email costs 1 credit; risky, unknown, invalid and failed checks cost nothing, and checking the same email again within 30 days is free.", Visual: Credits },
  { id: "answers", q: "What do valid, risky, unknown and invalid mean?", keys: "valid risky unknown invalid accept all catch-all catchall status result mean meaning confidence score", a: "Valid means the mail server confirmed the mailbox. Risky means it can’t be proven, for example a server that accepts every address. Unknown means no clear answer yet. Invalid needs proof; Oikko never calls an address invalid by guessing.", Visual: Answers },
  { id: "accuracy", q: "How do I know an answer is right?", keys: "accurate accuracy right correct trust proof evidence why reason wrong reliable", a: "Every result shows its evidence: the server’s reply, the mail provider, the company’s email pattern and each check that ran. A wrong address in your file is replaced with the right one, and the result says so.", Visual: () => <Shot name="proof" alt="An Oikko result showing the server reply and checks" /> },
  { id: "files", q: "Which files can I upload?", keys: "file files upload csv excel xlsx json tsv sheet google sheets import columns format size", a: "CSV, TSV, Excel and JSON up to 64 MB. Name, company, website and email columns are found for you, and your own columns stay in the export.", Visual: Files },
  { id: "speed", q: "How long does a list take?", keys: "long time fast speed minutes hours quick wait progress eta finish", a: "Oikko shows an estimate before you start and a live finish time while it runs. In our sandbox a 304-row list finished in about 90 seconds; real lists depend on how quickly each company’s mail server answers.", Visual: () => <Shot name="progress" alt="A list running with live progress in Oikko" /> },
  { id: "find", q: "Can it find emails I don’t have?", keys: "find finder missing name company domain guess pattern discover lookup person", a: "Yes. Give a name and a company, website or domain. Oikko learns the company’s email pattern from public evidence, ranks the likely addresses and checks them with the mail server. It returns not found rather than guess.", Visual: () => <Shot name="find" alt="Oikko finding a person’s work email" /> },
  { id: "agent", q: "Can my AI agent use Oikko?", keys: "ai agent mcp claude cursor chatgpt gemini windsurf n8n muse meta assistant api automation tool connector oauth", a: "Yes. Oikko is an MCP server at https://verify.oikkoai.com/mcp/. In Claude (web, desktop and Claude Code) and ChatGPT, add it as a custom connector and sign in with your Oikko account; no key to copy. Tools that take a key, such as Cursor, Windsurf, Gemini CLI, n8n and Meta Muse, use an API key from your workspace. Agents can find and verify emails and run whole lists.", Visual: Agents },
  { id: "muse", q: "How do I connect Meta Muse or another tool that uses a key?", keys: "muse meta connector custom skill key header bearer", a: "Add a custom connector for the MCP server at https://verify.oikkoai.com/mcp/ that authenticates with the header Authorization: Bearer and your workspace’s API key. Enter the key in the tool’s secure prompt, not in a chat, and save it so every chat can use it.", Visual: Agents },
  { id: "privacy", q: "What happens to my data?", keys: "data privacy gdpr secure security safe store delete retention share sell lists", a: "Your lists stay in your workspace, are not shown to other customers and are deleted 30 days after they were added. Oikko uses no advertising or analytics cookies and never sells data. Anyone can ask to be removed.", Visual: () => <p className="flex items-center gap-2 rounded-lg bg-slate-50 p-3 text-sm text-slate-700 ring-1 ring-slate-200"><Lock className="size-4 shrink-0" aria-hidden="true" />Read the full <a className="font-medium text-brand-700 underline" href="/privacy.html">privacy page</a>.</p> },
  { id: "start", q: "How do I get started?", keys: "start begin sign up signup account register access invite trial try demo login", a: "Oikko is invite-only while it opens up. Ask for access with your work email and you get a workspace with 100 free credits. Meanwhile, the demo at the top of this page walks through the real app.", Visual: () => <RequestForm id="ask-access" size="sm" /> },
];

export function findAnswer(text) {
  return bestMatch(QUESTIONS, text);
}

export function AskBox({ compact = false, autoFocus = false }) {
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const [picked, setPicked] = useState(compact ? null : QUESTIONS[0]);
  const input = useRef(null);
  const answer = useMemo(() => (asked ? findAnswer(asked) : picked), [asked, picked]);
  useEffect(() => { if (autoFocus) input.current?.focus(); }, [autoFocus]);

  function submit(event) {
    event.preventDefault();
    setAsked(text);
  }
  function choose(question) {
    setText("");
    setAsked("");
    setPicked(question);
  }
  const chips = compact ? QUESTIONS.slice(0, 5) : QUESTIONS;
  return (
    <div className={compact ? "flex flex-col" : "grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-x-8 lg:gap-y-4"}>
      <div className={compact ? "" : "lg:col-start-1 lg:row-start-1"}>
        <form onSubmit={submit} className="flex items-center gap-2 rounded-xl border border-slate-300 bg-white p-1.5 focus-within:border-slate-700 focus-within:ring-2 focus-within:ring-brand-200">
          <Search className="ml-2 size-4 shrink-0 text-slate-400" aria-hidden="true" />
          <label htmlFor={compact ? "ask-panel" : "ask-page"} className="sr-only">Your question</label>
          <input ref={input} id={compact ? "ask-panel" : "ask-page"} name="question" autoComplete="off" value={text} onChange={event => setText(event.target.value)} placeholder="Ask anything, like “do you send emails?”…" className="ring-inside min-w-0 flex-1 bg-transparent py-2 text-[15px] text-slate-900 outline-none placeholder:text-slate-500" />
          <button type="submit" className="shrink-0 rounded-lg bg-slate-950 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800">Ask</button>
        </form>
      </div>
      <div aria-live="polite" className={compact ? "order-last mt-5" : "lg:sticky lg:top-24 lg:col-start-2 lg:row-span-2 lg:row-start-1 lg:self-start"}>
        {answer ? (
          <article className="rounded-2xl bg-white p-5 ring-1 ring-slate-200 sm:p-6">
            <h3 className="flex items-start gap-2 text-lg font-semibold text-slate-950"><MessageCircleQuestionMark className="mt-1 size-5 shrink-0 text-brand-600" aria-hidden="true" />{answer.q}</h3>
            <p className="mt-3 leading-relaxed text-slate-700">{answer.a}</p>
            <div className="mt-5"><answer.Visual /></div>
          </article>
        ) : asked ? (
          <article className="rounded-2xl bg-white p-5 ring-1 ring-slate-200 sm:p-6">
            <h3 className="text-lg font-semibold text-slate-950">No answer here yet</h3>
            <p className="mt-2 text-slate-700">Send it to a person, and the answer comes back by email.</p>
            <div className="mt-4"><RequestForm key={asked} id={compact ? "ask-question-panel" : "ask-question-page"} kind="question" note={asked} size="sm" label="Send question" done="Sent. The answer will come to your inbox." /></div>
          </article>
        ) : (
          <p className="flex items-center gap-2 text-sm text-slate-500"><Clock className="size-4" aria-hidden="true" />Pick a question or type your own.</p>
        )}
      </div>
        <ul className={compact ? "mt-4 flex flex-wrap gap-2" : "space-y-1 lg:col-start-1 lg:row-start-2"}>
          {chips.map(question => (
            <li key={question.id}>
              <button type="button" onClick={() => choose(question)} aria-pressed={!asked && picked?.id === question.id}
                className={compact
                  ? "rounded-full px-3 py-1.5 text-left text-sm text-slate-700 ring-1 ring-slate-200 hover:bg-slate-50"
                  : `w-full rounded-lg px-3 py-2.5 text-left text-[15px] ${!asked && picked?.id === question.id ? "bg-slate-100 font-medium text-slate-950" : "text-slate-700 hover:bg-slate-50"}`}>
                {question.q}
              </button>
            </li>
          ))}
        </ul>
    </div>
  );
}

// The floating button in the corner opens the same answers in a panel.
export function AskLauncher() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => { if (event.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  useEffect(() => {
    const openIt = () => setOpen(true);
    window.addEventListener("oikko:ask", openIt);
    return () => window.removeEventListener("oikko:ask", openIt);
  }, []);
  return (
    <>
      {open && (
        <div role="dialog" aria-modal="false" aria-label="Ask Oikko" className="fixed bottom-20 right-4 z-40 max-h-[75dvh] w-[min(420px,calc(100vw-2rem))] overflow-y-auto overscroll-contain rounded-2xl bg-slate-50 p-4 shadow-[0_20px_70px_rgba(29,29,33,0.25)] ring-1 ring-slate-200">
          <div className="mb-3 flex items-center justify-between">
            <p className="font-semibold text-slate-950">Ask Oikko</p>
            <button type="button" onClick={() => setOpen(false)} className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 hover:text-slate-900" aria-label="Close"><X className="size-4" /></button>
          </div>
          <AskBox compact autoFocus />
        </div>
      )}
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="fixed bottom-4 right-4 z-40 flex items-center gap-2 rounded-full bg-slate-950 py-3 pl-4 pr-5 text-sm font-semibold text-white shadow-lg hover:bg-slate-800">
        <MessageCircleQuestionMark className="size-5" aria-hidden="true" />{open ? "Close" : "Ask a question"}
      </button>
    </>
  );
}

// Every question with its answer in the page (crawlers and search engines read them all);
// the first is open. The same list builds the FAQPage structured data at build time.
export function FaqList() {
  return (
    <div className="divide-y divide-slate-200 rounded-2xl ring-1 ring-slate-200">
      {QUESTIONS.map((question, index) => (
        <details key={question.id} id={`faq-${question.id}`} open={index === 0} className="group bg-white first:rounded-t-2xl last:rounded-b-2xl">
          <summary className="flex cursor-pointer list-none items-start gap-3 px-5 py-4 text-[17px] font-semibold text-slate-950 hover:bg-slate-50 [&::-webkit-details-marker]:hidden">
            <MessageCircleQuestionMark className="mt-1 size-5 shrink-0 text-brand-600" aria-hidden="true" />
            <h3 className="flex-1">{question.q}</h3>
            <span aria-hidden="true" className="mt-0.5 text-xl leading-none text-slate-400 transition-transform group-open:rotate-45">+</span>
          </summary>
          <div className="px-5 pb-5 pl-13">
            <p className="leading-relaxed text-slate-700">{question.a}</p>
            <div className="mt-4"><question.Visual /></div>
          </div>
        </details>
      ))}
    </div>
  );
}

export function faqStructuredData() {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: QUESTIONS.map(question => ({
      "@type": "Question",
      name: question.q,
      acceptedAnswer: { "@type": "Answer", text: question.a },
    })),
  };
}
