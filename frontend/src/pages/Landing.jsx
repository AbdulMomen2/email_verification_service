import { BadgeCheck, Bot, Braces, BriefcaseBusiness, Check, CircleDollarSign, CirclePlay, FileSpreadsheet, Lock, MailCheck, Menu, MessageCircleQuestionMark, Search, Send, ShieldCheck, Sparkles, Terminal, Upload, Users, X } from "lucide-react";
import { useEffect, useState } from "react";
import { AskLauncher, FaqList } from "../ui/AskOikko.jsx";
import { Brand } from "../ui/brands.jsx";
import ProductDemo from "../ui/ProductDemo.jsx";
import RequestForm from "../ui/RequestForm.jsx";
import { focusRequest } from "../lib/access.js";

// The public page at the site's root for visitors who are not signed in. Every picture is
// a real screen of the Oikko app (a sandbox workspace with fictional leads). Nothing here
// claims customers, quotes or usage figures that do not exist.


const WORDS = ["work emails", "sales leads", "founders", "your whole list"];
const scrollTo = id => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });

function Logo({ light = false }) {
  return (
    <span className="flex items-center gap-2">
      <svg viewBox="0 0 32 32" className="size-7" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#6a35e6" /><circle cx="16" cy="16" r="7" fill="none" stroke="#fff" strokeWidth="4" /></svg>
      <span className={`text-xl font-semibold tracking-tight ${light ? "text-white" : "text-slate-900"}`}>Oikko</span>
    </span>
  );
}

const askOpen = () => window.dispatchEvent(new Event("oikko:ask"));

function Header() {
  const [open, setOpen] = useState(false);
  const nav = [["demo", "Demo"], ["steps", "How it works"], ["agents", "AI agents"], ["pricing", "Pricing"]];
  return (
    <header className="sticky top-0 z-30 border-b border-slate-200/70 bg-white/85 backdrop-blur">
      <div className="mx-auto flex h-16 max-w-[1240px] items-center justify-between px-5">
        <a href="#/" aria-label="Oikko home"><Logo /></a>
        <nav className="hidden items-center gap-1 md:flex" aria-label="Main">
          {nav.map(([id, label]) => <button key={id} type="button" onClick={() => scrollTo(id)} className="rounded-lg px-3 py-2 text-[15px] font-medium text-slate-800 hover:bg-slate-100">{label}</button>)}
        </nav>
        <div className="hidden items-center gap-1 md:flex">
          <button type="button" onClick={askOpen} className="flex items-center gap-1.5 rounded-lg px-3 py-2 text-[15px] font-medium text-slate-800 hover:bg-slate-100"><MessageCircleQuestionMark className="size-4" aria-hidden="true" />Ask</button>
          <a href="#/login" className="rounded-lg px-3 py-2 text-[15px] font-medium text-slate-800 hover:bg-slate-100">Log in</a>
          <button type="button" onClick={focusRequest} className="ml-1 rounded-lg bg-slate-950 px-3.5 py-2 text-[15px] font-semibold text-white hover:bg-slate-800">Request access</button>
        </div>
        <button type="button" className="rounded-lg p-2 text-slate-800 md:hidden" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <X className="size-6" /> : <Menu className="size-6" />}
        </button>
      </div>
      {open && (
        <div className="border-t border-slate-200 bg-white px-5 pb-5 md:hidden">
          {nav.map(([id, label]) => <button key={id} type="button" onClick={() => { setOpen(false); scrollTo(id); }} className="block w-full py-3 text-left text-base font-medium text-slate-800">{label}</button>)}
          <button type="button" onClick={() => { setOpen(false); askOpen(); }} className="block w-full py-3 text-left text-base font-medium text-slate-800">Ask a question</button>
          <div className="mt-2 flex gap-2">
            <a href="#/login" className="flex-1 rounded-lg border border-slate-300 py-2.5 text-center font-semibold text-slate-900">Log in</a>
            <button type="button" onClick={() => { setOpen(false); focusRequest(); }} className="flex-1 rounded-lg bg-slate-950 py-2.5 text-center font-semibold text-white">Request access</button>
          </div>
        </div>
      )}
    </header>
  );
}

// Cycles once through the words, then rests; it pauses while pointed at.
function RotatingWord() {
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused || index === WORDS.length - 1 || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return undefined;
    const timer = setTimeout(() => setIndex(index + 1), 1600);
    return () => clearTimeout(timer);
  }, [index, paused]);
  return (
    <span onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}
      className="mx-1 inline-flex items-center rounded-lg bg-white px-2.5 align-baseline shadow-[0_1px_10px_rgba(29,29,33,0.10)] ring-1 ring-slate-200">
      <span key={WORDS[index]} className="landing-word font-medium text-slate-900">{WORDS[index]}</span>
    </span>
  );
}

// Accounts are by invitation for now: the box asks for access instead of opening a sign-up
// that would refuse the visitor. The request is stored on the server.
function EmailStart() {
  return <RequestForm id="landing-email" hint="Invite-only while we open up. 100 free credits once you’re in. No email is ever sent while checking." />;
}

const TRUST = [
  [MailCheck, "No email is ever sent", "Oikko asks the mail server and hangs up, so nobody receives anything."],
  [CircleDollarSign, "Pay only for verified", "Unknown, invalid and failed checks are free. So are repeats within 30 days."],
  [BadgeCheck, "Proof with every answer", "Server reply, provider and pattern, never a bare guess."],
  [Lock, "Your lists stay yours", "Kept in your workspace, deleted after 30 days, never sold."],
];

function Hero() {
  return (
    <section className="px-5 pt-14 sm:pt-20">
      <div className="mx-auto max-w-[1240px] text-center">
        <h1 className="text-balance text-[clamp(48px,7.6vw,112px)] font-[560] leading-[1.0] tracking-[-0.025em] text-slate-950">Emails you can send to</h1>
        <p className="mx-auto mt-6 max-w-3xl text-[clamp(18px,2.2vw,24px)] leading-snug text-slate-700">
          Find and verify <RotatingWord /> from a list, the API or your AI agent.
        </p>
        <EmailStart />
        <button type="button" onClick={() => scrollTo("demo")} className="mt-2 inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-[15px] font-medium text-slate-800 hover:bg-slate-100"><CirclePlay className="size-4" aria-hidden="true" />See the 1-minute demo</button>
      </div>
      <div id="demo" className="mx-auto mt-14 max-w-[1240px] scroll-mt-24"><ProductDemo /></div>
      <p className="mt-4 text-center text-sm text-slate-500">Real Oikko screens. The 304 leads and their companies are fictional.</p>
      <ul className="mx-auto mt-14 grid max-w-[1240px] gap-px overflow-hidden rounded-2xl border border-slate-200 bg-slate-200 sm:grid-cols-2 lg:grid-cols-4">
        {TRUST.map(([Icon, title, text]) => (
          <li key={title} className="bg-white p-5"><Icon className="size-5 text-brand-600" aria-hidden="true" /><p className="mt-3 font-semibold text-slate-950">{title}</p><p className="mt-1 text-sm text-slate-600">{text}</p></li>
        ))}
      </ul>
    </section>
  );
}

const STEPS = [
  { icon: Upload, title: "Upload", manual: ["Export leads from your CRM", "Rename and fix columns"], product: "Lists", line: "Any CSV, Excel or JSON", shot: "mapping" },
  { icon: Search, title: "Find", manual: ["Guess name@company patterns", "Search websites one by one"], product: "Finder", line: "Learns each company’s pattern", shot: "find" },
  { icon: MailCheck, title: "Verify", manual: ["Send and wait for bounces", "Damage your sender reputation"], product: "Verifier", line: "Asks the mail server, sends nothing", shot: "verify" },
  { icon: ShieldCheck, title: "Review", manual: ["Spot role and throwaway inboxes", "Check opt-outs by hand"], product: "Proof", line: "A reason for every answer", shot: "proof" },
  { icon: Send, title: "Send", manual: ["Clean the sheet again", "Hope the list holds up"], product: "Export", line: "Only the safe ones, your columns", shot: "export" },
];

const SHOT_SIZE = { mapping: [2136, 1000], find: [840, 1320], verify: [2136, 800], proof: [840, 1060], export: [1420, 760] };

const AGENTS = [["claude", "Claude"], ["cursor", "Cursor"], ["windsurf", "Windsurf"], ["gemini", "Gemini CLI"], ["n8n", "n8n"]];

function AgentChat() {
  return (
    <div className="mx-auto max-w-2xl space-y-3 py-4">
      <div className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-slate-900 px-4 py-2.5 text-sm text-white">Find and verify the founders in leads.csv, then give me the safe ones.</div>
      <div className="flex gap-3">
        <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-brand-600"><Bot className="size-4 text-white" aria-hidden="true" /></span>
        <div className="min-w-0 space-y-2">
          <p className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500"><Terminal className="size-3.5" aria-hidden="true" />oikko · <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">start_list_job</code> → <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">get_job_rows</code></p>
          <div className="rounded-2xl rounded-tl-md bg-slate-100 px-4 py-2.5 text-sm text-slate-800">Done: 304 rows. <b className="font-semibold">198 safe to send</b>, 41 risky, 55 don’t send, 10 still waiting on slow servers. The 198 are in safe-leads.csv.</div>
        </div>
      </div>
    </div>
  );
}

function WaysIn() {
  return (
    <div className="grid sm:grid-cols-3">
      <div className="flex items-center justify-between gap-3 border-b border-slate-200 p-4 sm:border-b-0 sm:border-r">
        <span className="font-semibold text-slate-900">MCP server</span>
        <span className="flex -space-x-1.5">{["mcp", "claude", "cursor", "gemini"].map(key => <span key={key} className="flex size-8 items-center justify-center rounded-full bg-white ring-2 ring-white"><span className="flex size-7 items-center justify-center rounded-full ring-1 ring-slate-200"><Brand name={key} className="size-4" /></span></span>)}</span>
      </div>
      <div className="flex items-center justify-between gap-3 border-b border-slate-200 p-4 sm:border-b-0 sm:border-r">
        <span className="font-semibold text-slate-900">REST API</span>
        <span className="flex flex-wrap justify-end gap-1 font-mono text-[11px]"><span className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700">POST /verify</span><span className="rounded bg-brand-50 px-1.5 py-0.5 text-brand-700">GET /lookups</span></span>
      </div>
      <div className="flex items-center justify-between gap-3 p-4">
        <span className="font-semibold text-slate-900">Files</span>
        <span className="flex items-center gap-2"><Brand name="sheets" className="size-5" /><FileSpreadsheet className="size-5 text-emerald-700" aria-label="Excel and CSV" /><Braces className="size-5 text-slate-700" aria-label="JSON" /></span>
      </div>
    </div>
  );
}

// Phones get one card per step, so each manual chore sits next to what replaces it.
function MobileSteps() {
  return (
    <div className="mt-10 space-y-4 lg:hidden">
      {STEPS.map((step, index) => (
        <div key={step.title} className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="flex items-center gap-2.5 border-b border-slate-200 bg-slate-50/70 px-4 py-3">
            <span className="flex size-8 items-center justify-center rounded-lg bg-white ring-1 ring-slate-200"><step.icon className="size-4 text-slate-800" aria-hidden="true" /></span>
            <span className="font-semibold text-slate-900">Step {index + 1}</span><span className="text-slate-500">{step.title}</span>
          </div>
          <div className="p-4">
            <p className="text-xs font-medium uppercase tracking-wide text-slate-500">By hand</p>
            <p className="mt-1 text-sm text-slate-500">{step.manual.join(". ")}.</p>
            <p className="mt-4 flex items-center gap-1.5 font-semibold text-slate-900"><span className="size-1.5 rounded-full bg-brand-600" aria-hidden="true" />With Oikko: {step.product}</p>
            <p className="mt-0.5 text-sm text-slate-600">{step.line}</p>
            <img src={`/shots/${step.shot}.webp`} alt={`Oikko ${step.product.toLowerCase()} screen`} loading="lazy" width={SHOT_SIZE[step.shot][0] / 2} height={SHOT_SIZE[step.shot][1] / 2} className="mt-3 h-44 w-full rounded-lg object-cover object-left-top ring-1 ring-slate-200" />
          </div>
        </div>
      ))}
      <div className="rounded-2xl border border-slate-200 bg-white p-4">
        <p className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold text-brand-700 ring-1 ring-brand-200"><Sparkles className="size-3.5" aria-hidden="true" />With your agent</p>
        <AgentChat />
      </div>
      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white"><WaysIn /></div>
    </div>
  );
}

function StepGrid() {
  return (
    <section id="steps" className="scroll-mt-20 px-5 py-20 sm:py-24">
      <div className="mx-auto max-w-[1240px]">
        <h2 className="text-balance text-center text-[clamp(30px,4vw,42px)] font-[560] leading-[1.1] tracking-[-0.02em] text-slate-950">From a list of names to emails you can send to</h2>
        <p className="mx-auto mt-4 max-w-2xl text-center text-lg text-slate-600">Five steps that used to take an afternoon, done in one upload or one message to your agent.</p>

        <MobileSteps />
        <div className="mt-12 hidden overflow-hidden rounded-2xl border border-slate-200 bg-white lg:grid lg:grid-cols-[repeat(5,minmax(0,1fr))_260px]">
          {STEPS.map((step, index) => (
            <div key={step.title} className="hidden items-center justify-center gap-2.5 border-b border-r border-slate-200 bg-slate-50/70 py-4 lg:flex">
              <span className="flex size-8 items-center justify-center rounded-lg bg-white ring-1 ring-slate-200"><step.icon className="size-4 text-slate-800" aria-hidden="true" /></span>
              <span className="font-semibold text-slate-900">Step {index + 1}</span>
              <span className="text-slate-500">{step.title}</span>
            </div>
          ))}
          <div className="hidden items-center justify-center gap-2 border-b border-slate-200 bg-slate-50/70 py-4 lg:flex"><Bot className="size-4 text-slate-800" aria-hidden="true" /><span className="font-semibold text-slate-900">Your agent</span></div>

          {STEPS.map((step, index) => (
            <div key={`m-${step.title}`} className="relative border-b border-slate-200 p-5 lg:border-r">
              {index === 0 && <span className="mb-3 inline-block rounded-full bg-white px-3 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200 lg:absolute lg:left-3 lg:top-0 lg:mb-0 lg:-translate-y-1/2">By hand</span>}
              <p className="mb-2 flex items-center gap-2 font-semibold text-slate-900 lg:hidden"><step.icon className="size-4" aria-hidden="true" />Step {index + 1}: {step.title}</p>
              <ul className="space-y-1.5 text-sm text-slate-500 lg:mt-3">{step.manual.map(item => <li key={item}>{item}</li>)}</ul>
            </div>
          ))}
          <div className="row-span-3 hidden flex-col border-b border-slate-200 bg-slate-50/60 p-5 lg:flex">
            <p className="text-sm font-medium text-slate-700">Works with any MCP client</p>
            <ul className="mt-5 space-y-4">
              {AGENTS.map(([key, name]) => <li key={key} className="flex items-center gap-3 text-[15px] font-medium text-slate-800"><span className="flex size-9 items-center justify-center rounded-lg bg-white ring-1 ring-slate-200"><Brand name={key} className="size-[18px]" /></span>{name}</li>)}
              <li className="flex items-center gap-3 text-[15px] font-medium text-slate-500"><span className="flex size-9 items-center justify-center rounded-lg bg-white ring-1 ring-slate-200"><Sparkles className="size-4" aria-hidden="true" /></span>ChatGPT, soon</li>
            </ul>
          </div>

          {STEPS.map((step, index) => (
            <div key={`p-${step.title}`} className="relative border-b border-slate-200 p-3 lg:border-r">
              {index === 0 && <span className="absolute left-3 top-0 z-10 -translate-y-1/2 rounded-full bg-white px-3 py-1 text-xs font-semibold text-brand-700 ring-1 ring-brand-200">With Oikko</span>}
              <div className="flex h-full flex-col overflow-hidden rounded-xl bg-gradient-to-b from-brand-50/70 to-white ring-1 ring-slate-200/70">
                <div className="px-4 pt-5">
                  <p className="flex items-center gap-1.5 font-semibold text-slate-900"><span className="size-1.5 rounded-full bg-brand-600" aria-hidden="true" />{step.product}</p>
                  <p className="mt-1 text-sm text-slate-600">{step.line}</p>
                </div>
                <div className="mx-4 mt-4 h-36 overflow-hidden rounded-t-lg bg-white shadow-sm ring-1 ring-slate-200">
                  <img src={`/shots/${step.shot}.webp`} alt={`Oikko ${step.product.toLowerCase()} screen`} loading="lazy" width={SHOT_SIZE[step.shot][0] / 2} height={SHOT_SIZE[step.shot][1] / 2} className={`h-auto max-w-none ${step.shot === "find" || step.shot === "proof" ? "w-[150%]" : "w-[230%]"}`} />
                </div>
              </div>
            </div>
          ))}

          <div className="relative border-b border-slate-200 p-5 lg:col-span-5 lg:border-r">
            <span className="mb-4 inline-flex items-center gap-1.5 rounded-full bg-white px-3 py-1 text-xs font-semibold text-brand-700 ring-1 ring-brand-200 lg:absolute lg:left-3 lg:top-0 lg:mb-0 lg:-translate-y-1/2"><Sparkles className="size-3.5" aria-hidden="true" />With your agent</span>
            <AgentChat />
          </div>

          <div className="lg:col-span-5 lg:border-r lg:border-slate-200"><WaysIn /></div>
          <div className="hidden border-slate-200 bg-slate-50/60 lg:block" aria-hidden="true" />
        </div>
      </div>
    </section>
  );
}

const AUDIENCE = [
  [Users, "Sales teams", "Verify the list before a campaign, so bounces don’t burn your domains and sender score."],
  [BriefcaseBusiness, "Agencies", "Run every client’s list in its own upload, with the client’s columns kept and a reason for each answer."],
  [Sparkles, "Founders", "Find the right person’s email from a name and a company, without guessing formats."],
  [Bot, "AI agents and automations", "Let Claude, Cursor, Meta Muse or n8n find and verify emails as one step of a larger job."],
];

function Audience() {
  return (
    <section className="px-5 pb-20 sm:pb-24">
      <div className="mx-auto max-w-[1240px]">
        <h2 className="text-balance text-[clamp(28px,3.4vw,40px)] font-[560] leading-[1.1] tracking-[-0.02em] text-slate-950">Built for people who send cold email</h2>
        <div className="mt-10 grid gap-x-10 gap-y-8 sm:grid-cols-2 lg:grid-cols-4">
          {AUDIENCE.map(([Icon, title, text]) => (
            <div key={title} className="border-t border-slate-900 pt-5">
              <Icon className="size-5 text-slate-900" aria-hidden="true" />
              <h3 className="mt-4 text-lg font-semibold text-slate-950">{title}</h3>
              <p className="mt-2 leading-relaxed text-slate-600">{text}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

const FEATURES = [
  { shot: "results", w: 2136, h: 1120, title: "A 304-row list, checked in about 90 seconds", text: "Upload once. Oikko verifies the emails you have, finds the missing ones and sorts every row into safe to send, risky, don’t send or still waiting.", points: ["Live progress and finish time", "Duplicates removed before you pay", "Your own columns kept in the export"] },
  { shot: "proof", w: 840, h: 1060, narrow: true, title: "Every answer shows its proof", text: "Open any row to see the mail server’s reply, the pattern it matched and each check that ran. A wrong address in your file is replaced with the right one, and says so.", points: ["Server reply, provider and pattern", "Never called invalid without proof", "Accept-all servers scored, not guessed"] },
  { shot: "verify", w: 2136, h: 800, title: "Paste a few, or send thousands", text: "The same checks behind one box, a bulk upload, the REST API and the MCP server. Each answer comes with a plain reason.", points: ["Role and throwaway inboxes flagged", "Slow servers retried for you", "Repeat checks free for 30 days"] },
];

function Features() {
  return (
    <section className="bg-slate-50 px-5 py-20 sm:py-24">
      <div className="mx-auto max-w-[1240px] space-y-20 sm:space-y-24">
        {FEATURES.map((feature, index) => (
          <div key={feature.shot} className={`grid items-center gap-10 lg:gap-14 ${feature.narrow ? "lg:grid-cols-[1fr_minmax(0,420px)]" : "lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]"} ${index % 2 ? "lg:[&>*:first-child]:order-2" : ""}`}>
            <div>
              <h2 className="text-balance text-[clamp(28px,3.4vw,40px)] font-[560] leading-[1.1] tracking-[-0.02em] text-slate-950">{feature.title}</h2>
              <p className="mt-4 max-w-xl text-lg leading-relaxed text-slate-600">{feature.text}</p>
              <ul className="mt-6 space-y-2.5">{feature.points.map(point => <li key={point} className="flex items-center gap-2.5 text-[15px] text-slate-800"><Check className="size-4 text-brand-600" aria-hidden="true" />{point}</li>)}</ul>
            </div>
            <img src={`/shots/${feature.shot}.webp`} alt={`Oikko screen: ${feature.title}`} loading="lazy" width={feature.w / 2} height={feature.h / 2}
              className={`h-auto w-full rounded-2xl bg-white shadow-[0_18px_60px_rgba(29,29,33,0.14)] ring-1 ring-slate-200 ${feature.narrow ? "mx-auto max-w-[420px]" : ""}`} />
          </div>
        ))}
      </div>
    </section>
  );
}

const CLIENTS = [
  { id: "claude-code", label: "Claude Code", brand: "claude", kind: "Terminal", code: 'claude mcp add --transport http oikko https://verify.oikkoai.com/mcp/ \\\n  --header "Authorization: Bearer YOUR_OIKKO_API_KEY"' },
  { id: "claude", label: "Claude", brand: "claude", kind: "Settings → Connectors → Add custom connector", code: "URL:             https://verify.oikkoai.com/mcp/\nRequest header:  Authorization: Bearer YOUR_OIKKO_API_KEY" },
  { id: "cursor", label: "Cursor", brand: "cursor", kind: "~/.cursor/mcp.json", code: '{\n  "mcpServers": {\n    "oikko": {\n      "url": "https://verify.oikkoai.com/mcp/",\n      "headers": { "Authorization": "Bearer YOUR_OIKKO_API_KEY" }\n    }\n  }\n}' },
  { id: "windsurf", label: "Windsurf", brand: "windsurf", kind: "~/.codeium/windsurf/mcp_config.json", code: '{\n  "mcpServers": {\n    "oikko": {\n      "serverUrl": "https://verify.oikkoai.com/mcp/",\n      "headers": { "Authorization": "Bearer YOUR_OIKKO_API_KEY" }\n    }\n  }\n}' },
  { id: "muse", label: "Meta Muse", brand: "meta", kind: "In a Muse chat", code: "Add a custom connector for the MCP server at\nhttps://verify.oikkoai.com/mcp/\nIt authenticates with the header\nAuthorization: Bearer <my key>\n\nThen: enter the key in Muse’s secure prompt (never in the chat),\nand save the connector as a skill so every chat can use it." },
  { id: "gemini", label: "Gemini CLI", brand: "gemini", kind: "~/.gemini/settings.json", code: '{\n  "mcpServers": {\n    "oikko": {\n      "httpUrl": "https://verify.oikkoai.com/mcp/",\n      "headers": { "Authorization": "Bearer YOUR_OIKKO_API_KEY" }\n    }\n  }\n}' },
];

function Agents() {
  const [active, setActive] = useState("claude-code");
  const [copied, setCopied] = useState(false);
  const client = CLIENTS.find(item => item.id === active);
  async function copy() {
    try { await navigator.clipboard.writeText(client.code); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* clipboard blocked */ }
  }
  return (
    <section id="agents" className="scroll-mt-20 px-5 py-20 sm:py-24">
      <div className="mx-auto grid max-w-[1240px] items-center gap-12 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div>
          <h2 className="text-balance text-[clamp(28px,3.4vw,40px)] font-[560] leading-[1.1] tracking-[-0.02em] text-slate-950">Give your AI agent an email checker</h2>
          <p className="mt-4 text-lg leading-relaxed text-slate-600">Oikko is an MCP server. Your agent can find one email, verify a hundred or run a whole list, with the same checks and credits as the app.</p>
          <ul className="mt-6 grid gap-2 font-mono text-[13px] text-slate-700 sm:grid-cols-2">
            {["find_email", "verify_emails", "start_list_job", "get_job_rows", "check_domain", "get_usage"].map(name => <li key={name} className="rounded-lg bg-slate-100 px-3 py-2">{name}</li>)}
          </ul>
          <p className="mt-6 text-sm text-slate-500">Needs an API key for your workspace: ask us once you’re in. Self-serve keys are coming to Settings. ChatGPT needs an OAuth sign-in that Oikko adds next.</p>
        </div>
        <div className="overflow-hidden rounded-2xl bg-slate-950 shadow-[0_18px_60px_rgba(29,29,33,0.2)]">
          <div role="tablist" aria-label="Agent" className="flex gap-1 overflow-x-auto border-b border-white/10 p-2 [scrollbar-width:none]">
            {CLIENTS.map(item => (
              <button key={item.id} type="button" role="tab" aria-selected={active === item.id} onClick={() => { setActive(item.id); setCopied(false); }}
                className={`flex items-center gap-2 whitespace-nowrap rounded-lg px-3 py-2 text-sm font-semibold ${active === item.id ? "bg-white/10 text-white" : "text-slate-400 hover:text-white"}`}>
                <Brand name={item.brand} className="size-4" color={item.brand === "cursor" || item.brand === "windsurf" ? "#ffffff" : undefined} />{item.label}
              </button>
            ))}
          </div>
          <div role="tabpanel" className="p-5">
            <div className="flex items-center justify-between gap-3"><span className="truncate text-xs font-medium text-slate-400">{client.kind}</span>
              <button type="button" onClick={copy} className="rounded-md px-2 py-1 text-xs font-semibold text-slate-300 hover:bg-white/10 hover:text-white">{copied ? "Copied" : "Copy"}</button>
            </div>
            <pre className="mt-3 overflow-x-auto font-mono text-[13px] leading-relaxed text-slate-100"><code>{client.code}</code></pre>
          </div>
        </div>
      </div>
    </section>
  );
}

function Pricing() {
  const items = [["100", "free credits when you sign up"], ["1", "credit for each verified email"], ["0", "for unknown, invalid or failed checks"]];
  return (
    <section id="pricing" className="scroll-mt-20 border-y border-slate-200 bg-slate-50 px-5 py-20 sm:py-24">
      <div className="mx-auto max-w-[1240px]">
        <h2 className="text-balance text-center text-[clamp(28px,3.4vw,40px)] font-[560] leading-[1.1] tracking-[-0.02em] text-slate-950">Pay only for emails that are verified</h2>
        <dl className="mx-auto mt-12 grid max-w-4xl gap-4 sm:grid-cols-3">
          {items.map(([number, text]) => (
            <div key={text} className="rounded-2xl bg-white p-6 ring-1 ring-slate-200">
              <dt className="sr-only">{text}</dt>
              <dd><span className="block text-5xl font-[560] tabular-nums tracking-tight text-slate-950">{number}</span><span className="mt-2 block text-[15px] text-slate-600">{text}</span></dd>
            </div>
          ))}
        </dl>
        <p className="mt-6 text-center text-sm text-slate-500">Credit packages for larger lists. Checking the same email again within 30 days is free.</p>
        <p className="mt-6 text-center"><button type="button" onClick={focusRequest} className="inline-flex rounded-xl bg-slate-950 px-5 py-3 font-semibold text-white hover:bg-slate-800">Request access</button></p>
      </div>
    </section>
  );
}

function Questions() {
  return (
    <section id="faq" className="scroll-mt-20 px-5 py-20 sm:py-24">
      <div className="mx-auto max-w-[1240px] lg:grid lg:grid-cols-[minmax(0,4fr)_minmax(0,8fr)] lg:gap-12">
        <div className="lg:sticky lg:top-24 lg:self-start">
          <h2 className="text-balance text-[clamp(28px,3.4vw,40px)] font-[560] leading-[1.1] tracking-[-0.02em] text-slate-950">Frequently asked questions</h2>
          <p className="mt-4 text-lg text-slate-600">What people ask before they start, each answered with the screen or rule behind it.</p>
          <div className="mt-8 rounded-2xl bg-slate-50 p-5 ring-1 ring-slate-200">
            <p className="font-semibold text-slate-950">Not here?</p>
            <p className="mt-1 text-sm text-slate-600">Ask in your own words. Questions this page can’t answer go to a person, and the answer comes by email.</p>
            <button type="button" onClick={askOpen} className="mt-4 rounded-lg bg-slate-950 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800">Ask a question</button>
          </div>
        </div>
        <div className="mt-10 lg:mt-0"><FaqList /></div>
      </div>
    </section>
  );
}

function FinalCall() {
  return (
    <section className="px-5 pb-20">
      <div className="mx-auto max-w-[1240px] rounded-3xl bg-slate-950 px-6 py-16 text-center">
        <h2 className="text-balance text-[clamp(28px,3.4vw,40px)] font-[560] leading-[1.1] tracking-[-0.02em] text-white">Send to people who exist</h2>
        <p className="mt-3 text-lg text-slate-300">Invite-only for now. 100 free credits once you’re in.</p>
        <div className="mt-8 flex justify-center gap-3">
          <button type="button" onClick={focusRequest} className="inline-flex items-center gap-1.5 rounded-xl bg-white px-6 py-3 font-semibold text-slate-950 hover:bg-slate-100">Request access</button>
          <a href="#/login" className="rounded-xl px-6 py-3 font-semibold text-white ring-1 ring-inset ring-white/30 hover:bg-white/10">Log in</a>
        </div>
      </div>
    </section>
  );
}

function Footer() {
  const columns = [
    ["Product", [["Find emails", () => scrollTo("steps")], ["Verify emails", () => scrollTo("steps")], ["Bulk lists", () => scrollTo("demo")], ["Pricing", () => scrollTo("pricing")]]],
    ["Connect", [["MCP server", () => scrollTo("agents")], ["Claude and Cursor", () => scrollTo("agents")], ["Meta Muse", () => scrollTo("agents")], ["REST API", () => scrollTo("agents")]]],
    ["Help", [["Ask a question", askOpen], ["Common questions", () => scrollTo("faq")], ["Privacy", "/privacy.html"], ["Log in", "#/login"]]],
  ];
  return (
    <footer className="border-t border-slate-200 bg-slate-50 px-5 pb-10 pt-14">
      <div className="mx-auto grid max-w-[1240px] gap-10 md:grid-cols-[minmax(0,1.4fr)_repeat(3,minmax(0,1fr))]">
        <div>
          <Logo />
          <p className="mt-4 max-w-xs text-sm leading-relaxed text-slate-600">Find and verify work emails from a list, the API or your AI agent, without sending a single one.</p>
        </div>
        {columns.map(([title, links]) => (
          <div key={title}>
            <h2 className="text-sm font-semibold text-slate-950">{title}</h2>
            <ul className="mt-4 space-y-3 text-sm text-slate-600">
              {links.map(([label, target]) => (
                <li key={label}>{typeof target === "string"
                  ? <a href={target} className="hover:text-slate-950">{label}</a>
                  : <button type="button" onClick={target} className="hover:text-slate-950">{label}</button>}</li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <p className="mx-auto mt-12 max-w-[1240px] border-t border-slate-200 pt-6 text-sm text-slate-500">© {new Date().getFullYear()} Oikko AI. Mailbox checks run from Oikko’s own checking servers and never deliver a message.</p>
    </footer>
  );
}

export default function Landing() {
  useEffect(() => { // /#faq and the like: go to that section once the page is drawn
    const target = window.location.hash.replace(/^#\/?/, "");
    if (target) document.getElementById(target)?.scrollIntoView({ block: "start" });
  }, []);
  return (
    <div className="landing min-h-dvh bg-white text-slate-900">
      <a href="#/" onClick={event => { event.preventDefault(); document.getElementById("landing-main")?.focus(); }} className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-white focus:px-4 focus:py-2">Skip to content</a>
      <Header />
      <main id="landing-main" tabIndex={-1} className="focus:outline-none">
        <Hero />
        <StepGrid />
        <Audience />
        <Features />
        <Agents />
        <Pricing />
        <Questions />
        <FinalCall />
      </main>
      <Footer />
      <AskLauncher />
    </div>
  );
}
