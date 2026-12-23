import { ArrowLeft, ArrowRight, BookOpen, Check, Maximize2, Minimize2, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { focusRequest } from "../lib/access.js";

// An interactive demo made of real screens of the Oikko app (a sandbox workspace with a
// 304-row list of fictional leads, checked by the real pipeline against simulated mail
// servers). Each step highlights one part of a screen and explains it.

const W = 1440;
const H = 900;

const CHAPTERS = [
  { id: "bulk", title: "Find and verify a list", steps: [
    { shot: "c01-upload", url: "#/jobs/new", rect: [747, 205, 869, 241], title: "Upload any list", text: "Drop a CSV, Excel or JSON export from your CRM or prospecting tool, up to 64 MB. Here: 304 leads." },
    { shot: "c02-mapping", url: "#/jobs/new", rect: [404, 285, 1408, 466], title: "Columns are found for you", text: "First name, last name, company, website and email are detected. Your own columns stay in the export." },
    { shot: "c02-mapping", url: "#/jobs/new", rect: [404, 108, 990, 180], title: "Know the cost before you start", text: "1 duplicate removed. At most 303 credits, but you pay only for emails that come back verified." },
    { shot: "c02-mapping", url: "#/jobs/new", rect: [404, 852, 554, 887], title: "One button", text: "Oikko verifies the emails in the file and finds the missing ones from name and company." },
    { shot: "c04-running2", url: "#/jobs/q1-outbound", rect: [388, 70, 1424, 187], title: "Watch it run", text: "Live progress and counts. 261 of 304 rows were done in under a minute." },
    { shot: "c05-later", url: "#/jobs/q1-outbound", rect: [388, 76, 1424, 141], title: "Ready to send", text: "198 safe to send, 41 risky, 55 not to send. 10 slow servers are still answering; recheck them with one click." },
    { shot: "c06-detail", url: "#/jobs/q1-outbound", rect: [1036, 192, 1424, 253], title: "Wrong emails get replaced", text: "lpetrov@brightloom.io does not exist. Oikko found lena.petrov@ instead and shows the server reply and pattern behind it." },
    { shot: "c08-export", url: "#/jobs/q1-outbound", rect: [440, 116, 646, 298], title: "Export what you need", text: "All results, or only the safe ones, with your original columns, ready for your sending tool." },
  ] },
  { id: "find", title: "Find one person", steps: [
    { shot: "d02-find-typed", url: "#/find", rect: [80, 60, 362, 316], title: "A name and a company", text: "Type a person and a domain, website or company name." },
    { shot: "d03-find-result", url: "#/find", rect: [1024, 64, 1428, 560], title: "Found and proven", text: "The mail server confirmed ines.ricci@glasshouse.ai. The pattern matches 4 colleagues already verified." },
  ] },
  { id: "verify", title: "Verify emails", steps: [
    { shot: "e02-verify-result", url: "#/verify", rect: [376, 88, 1436, 396], title: "Paste many at once", text: "Every answer has a reason: mailbox exists, role address, domain can’t receive mail, server accepts everything, or still waiting." },
  ] },
  { id: "usage", title: "Usage and credits", steps: [
    { shot: "f01-usage", url: "#/usage", rect: [208, 80, 1304, 198], title: "See what you used", text: "Emails verified, people searched and credits used, by day. Upload your sender’s bounce report to check the answers." },
  ] },
];

const STEPS = CHAPTERS.flatMap((chapter, c) => chapter.steps.map((step, s) => ({ ...step, chapter: c, inChapter: s, chapterSize: chapter.steps.length })));
const pct = (value, total) => `${(value / total) * 100}%`;

// Where the guide sits beside the highlight, and which side its pointer is on.
function tooltipPlace([x0, y0, x1, y1]) {
  const top = pct(Math.min(y0, H - 300), H);
  if (x1 / W < 0.58) return { style: { left: pct(x1 + 24, W), top }, side: "left" };
  if (x0 / W > 0.42) return { style: { right: pct(W - x0 + 24, W), top }, side: "right" };
  return { style: { left: pct(Math.min(x0, W - 380), W), top: pct(Math.min(y1 + 20, H - 260), H) }, side: "top" };
}

const POINTER = { left: "-left-1.5 top-6", right: "-right-1.5 top-6", top: "left-8 -top-1.5" };

export default function ProductDemo() {
  const [index, setIndex] = useState(0);
  const [finished, setFinished] = useState(false);
  const [menu, setMenu] = useState(false);
  const [full, setFull] = useState(false);
  const frame = useRef(null);
  const step = STEPS[index];
  const [x0, y0, x1, y1] = step.rect;
  const place = tooltipPlace(step.rect);

  const next = useCallback(() => { if (index === STEPS.length - 1) setFinished(true); else setIndex(index + 1); }, [index]);
  const back = useCallback(() => { setFinished(false); setIndex(Math.max(0, index - 1)); }, [index]);
  const goChapter = c => { setIndex(STEPS.findIndex(item => item.chapter === c)); setFinished(false); setMenu(false); };

  useEffect(() => { // load the next screen early, so a click never waits
    const upcoming = STEPS[index + 1];
    if (upcoming) new Image().src = `/demo/${upcoming.shot}.webp`;
  }, [index]);
  useEffect(() => {
    const onKey = event => {
      if (!frame.current?.contains(document.activeElement) && document.fullscreenElement !== frame.current) return;
      if (event.key === "ArrowRight") next();
      if (event.key === "ArrowLeft") back();
    };
    const onFull = () => setFull(document.fullscreenElement === frame.current);
    window.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFull);
    return () => { window.removeEventListener("keydown", onKey); document.removeEventListener("fullscreenchange", onFull); };
  }, [next, back]);

  function toggleFull() {
    if (document.fullscreenElement) document.exitFullscreen();
    else frame.current?.requestFullscreen?.();
  }

  const tip = (
    <div className="pointer-events-auto relative w-[min(340px,100%)] rounded-xl bg-brand-600 p-4 text-left text-white shadow-2xl">
      {place && <span className={`absolute hidden size-3 rotate-45 bg-brand-600 md:block ${POINTER[place.side]}`} aria-hidden="true" />}
      <p className="text-[11px] font-semibold uppercase tracking-wide text-brand-100">{CHAPTERS[step.chapter].title} · {step.inChapter + 1} / {step.chapterSize}</p>
      <p className="mt-1.5 text-base font-semibold">{step.title}</p>
      <p className="mt-1 text-sm leading-relaxed text-brand-50">{step.text}</p>
      <div className="mt-3 flex items-center justify-between">
        <button type="button" onClick={back} disabled={index === 0} className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-sm font-medium text-brand-100 hover:bg-white/10 disabled:invisible"><ArrowLeft className="size-4" />Back</button>
        <button type="button" onClick={next} className="flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 text-sm font-semibold text-brand-700 hover:bg-brand-50">
          {step.inChapter === step.chapterSize - 1 && step.chapter < CHAPTERS.length - 1 ? CHAPTERS[step.chapter + 1].title : index === STEPS.length - 1 ? "Finish" : "Next"}<ArrowRight className="size-4" />
        </button>
      </div>
    </div>
  );

  return (
    <div ref={frame} tabIndex={-1} className={`relative mx-auto overflow-hidden rounded-2xl bg-white shadow-[0_16px_60px_rgba(29,29,33,0.18)] ring-1 ring-slate-200 outline-none focus-visible:ring-2 focus-visible:ring-brand-500 ${full ? "flex h-full w-full flex-col justify-center rounded-none bg-slate-900" : "max-w-6xl"}`}>
      <div className="flex items-center gap-3 border-b border-slate-200 bg-slate-50 px-4 py-2">
        <span className="flex gap-1.5" aria-hidden="true"><span className="size-2.5 rounded-full bg-slate-300" /><span className="size-2.5 rounded-full bg-slate-300" /><span className="size-2.5 rounded-full bg-slate-300" /></span>
        <span className="flex-1 truncate text-center text-xs text-slate-500">verify.oikkoai.com/{step.url}</span>
        <button type="button" onClick={toggleFull} className="rounded-md p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-800" aria-label={full ? "Leave full screen" : "Full screen"}>{full ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}</button>
      </div>

      <div className="relative" style={{ aspectRatio: `${W} / ${H}` }}>
        <img src={`/demo/${step.shot}.webp`} alt={`Oikko app: ${step.title}`} width={W} height={H} className="absolute inset-0 h-full w-full select-none" draggable="false" fetchPriority={index === 0 ? "high" : "auto"} />
        {!finished && (
          <>
            <button type="button" onClick={next} aria-label={`${step.title}. Next step`}
              className="absolute rounded-lg ring-2 ring-brand-500 transition-[left,top,width,height] duration-300"
              style={{ left: pct(x0 - 6, W), top: pct(y0 - 6, H), width: pct(x1 - x0 + 12, W), height: pct(y1 - y0 + 12, H), boxShadow: "0 0 0 9999px rgba(21,21,24,0.42)" }}>
              <span className="pointer-events-none absolute -left-2 top-1/2 flex size-4 -translate-y-1/2" aria-hidden="true">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-brand-400 opacity-80" />
                <span className="relative inline-flex size-4 rounded-full border-2 border-white bg-brand-600" />
              </span>
            </button>
            <div className="pointer-events-none absolute hidden md:block" style={place.style}>{tip}</div>
          </>
        )}
        {finished && (
          <div className="absolute inset-0 flex items-center justify-center bg-slate-950/60 p-6">
            <div className="max-w-md rounded-2xl bg-white p-7 text-center shadow-2xl">
              <span className="mx-auto flex size-12 items-center justify-center rounded-full bg-emerald-100 text-emerald-700"><Check className="size-6" /></span>
              <p className="mt-4 text-xl font-semibold text-slate-900">Now try it on your own list</p>
              <p className="mt-2 text-sm text-slate-600">Invite-only for now: ask for access and get 100 free credits.</p>
              <div className="mt-6 flex justify-center gap-2">
                <button type="button" onClick={() => { setFinished(false); setIndex(0); }} className="flex items-center gap-1.5 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-50"><RotateCcw className="size-4" />Watch again</button>
                <button type="button" onClick={async () => { setFinished(false); if (document.fullscreenElement) await document.exitFullscreen(); focusRequest(); }} className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800">Request access</button>
              </div>
            </div>
          </div>
        )}

        <div className="absolute bottom-3 left-3">
          <button type="button" onClick={() => setMenu(!menu)} aria-expanded={menu} className="flex items-center gap-2 rounded-lg bg-brand-600 px-3 py-2 text-sm font-semibold text-white shadow-lg hover:bg-brand-700">
            <BookOpen className="size-4" />{CHAPTERS[step.chapter].title}<span className="rounded-full bg-black/25 px-1.5 text-xs">{step.chapter + 1}/{CHAPTERS.length}</span>
          </button>
          {menu && (
            <div className="absolute bottom-12 left-0 w-64 rounded-xl bg-white p-2 shadow-2xl ring-1 ring-slate-200">
              <div className="flex items-center justify-between px-2 py-1"><span className="text-xs font-semibold uppercase text-slate-500">Chapters</span><button type="button" onClick={() => setMenu(false)} aria-label="Close chapters" className="rounded p-1 text-slate-400 hover:text-slate-700"><X className="size-3.5" /></button></div>
              {CHAPTERS.map((chapter, c) => (
                <button key={chapter.id} type="button" onClick={() => goChapter(c)} className={`flex w-full items-center justify-between rounded-lg px-2 py-2 text-left text-sm ${c === step.chapter ? "bg-brand-50 font-semibold text-brand-700" : "text-slate-700 hover:bg-slate-50"}`}>
                  <span>{c + 1}. {chapter.title}</span><span className="text-xs text-slate-400">{chapter.steps.length} {chapter.steps.length === 1 ? "step" : "steps"}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
      {!finished && <div className="border-t border-slate-200 bg-white p-3 md:hidden">{tip}</div>}
      <div className="h-1 bg-slate-100" aria-hidden="true"><div className="h-full bg-brand-600 transition-[width]" style={{ width: `${((finished ? STEPS.length : index + 1) / STEPS.length) * 100}%` }} /></div>
    </div>
  );
}
