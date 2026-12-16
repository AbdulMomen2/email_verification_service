import { JellyBlobMascot } from "feral-blob";
import { PullCord } from "pullcord";
import { useState } from "react";
import { cx, Dialog, Button } from "./kit.jsx";

const NAV = [
  ["verify", "Verify emails", "M5 13l4 4L19 7"],
  ["find", "Find emails", "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35"],
  ["jobs", "Lists & jobs", "M4 6h16M4 12h16M4 18h10"],
  ["health", "Probe health", "M22 12h-4l-3 9L9 3l-3 9H2"],
];

// The campaign add-on (OIKKO_FEATURE_CAMPAIGNS).
const CAMPAIGN_NAV = [
  ["overview", "Campaign overview", "M3 12l9-9 9 9M5 10v10h14V10"],
  ["lists", "Contact lists", "M4 6h16M4 12h16M4 18h10"],
  ["runs", "Campaign runs", "M5 13l4 4L19 7"],
  ["evidence", "Mailbox evidence", "M9 12l2 2 4-4M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z"],
  ["suppression", "Suppression", "M5 5l14 14M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18"],
  ["campaigns", "Campaigns", "M4 4h16v12H5.17L4 17.17zM8 9h8M8 13h5"],
];

const SETTINGS = ["settings", "Settings", "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"];

export const Icon = ({ path, className = "size-5" }) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true"><path d={path} /></svg>
);

export default function Shell({ user, features = {}, section, dark, onTheme, onLogout, children }) {
  const [menu, setMenu] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const nav = (
    <nav className="flex-1 space-y-1 px-3" aria-label="Main">
      {[...NAV, ...(features.campaigns ? [null, ...CAMPAIGN_NAV] : []), null, SETTINGS].map((item, index) => item === null ? (
        <p key={`divider-${index}`} className="px-3 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
          {index === NAV.length && features.campaigns ? "Campaign add-on" : "Workspace"}
        </p>
      ) : (
        <a key={item[0]} href={`#/${item[0]}`} onClick={() => setMenu(false)} aria-current={section === item[0] ? "page" : undefined}
          className={cx("flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition",
            section === item[0] ? "bg-brand-50 text-brand-700 dark:bg-brand-500/15 dark:text-brand-200" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-white")}>
          <Icon path={item[2]} />{item[1]}
        </a>
      ))}
    </nav>
  );
  const sidebar = (
    <div className="flex h-full flex-col gap-4 py-5">
      <a href="#/verify" className="flex items-center gap-2 px-6">
        <span className="size-9"><JellyBlobMascot mood="happy" eyeStyle="v2" /></span>
        <span className="font-display text-lg font-semibold">Oikko</span>
      </a>
      <p className="px-6 text-xs font-medium uppercase tracking-wide text-slate-400">{user.workspace_name}</p>
      {nav}
      <div className="mx-3 rounded-xl bg-slate-50 p-3 dark:bg-slate-800/60">
        <p className="truncate text-sm font-medium">{user.name}</p>
        <p className="truncate text-xs text-slate-500">{user.email}</p>
        <Button size="sm" variant="ghost" className="mt-2 w-full" onClick={() => setLeaving(true)}>Sign out</Button>
      </div>
    </div>
  );
  async function signOut() {
    setBusy(true);
    try { await onLogout(); } finally { setBusy(false); }
  }
  return (
    <div className="min-h-screen">
      <PullCord onPull={onTheme} pulled={!dark} ariaLabel="Toggle dark mode" />
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-slate-200 bg-white lg:block dark:border-slate-800 dark:bg-slate-900">{sidebar}</aside>
      {menu && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <button type="button" aria-label="Close menu" className="absolute inset-0 bg-slate-900/40" onClick={() => setMenu(false)} />
          <aside className="absolute inset-y-0 left-0 w-72 bg-white shadow-xl dark:bg-slate-900">{sidebar}</aside>
        </div>
      )}
      <div className="min-w-0 lg:pl-64">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-slate-200 bg-white/80 px-4 backdrop-blur lg:hidden dark:border-slate-800 dark:bg-slate-900/80">
          <button type="button" className="rounded-md p-1.5 hover:bg-slate-100 dark:hover:bg-slate-800" aria-label="Open menu" onClick={() => setMenu(true)}>
            <Icon path="M4 6h16M4 12h16M4 18h16" />
          </button>
          <span className="font-display font-semibold">Oikko</span>
        </header>
        <main className="mx-auto min-w-0 max-w-7xl px-4 py-8 sm:px-6 lg:px-8">{children}</main>
      </div>
      <Dialog open={leaving} onClose={() => setLeaving(false)} title="Sign out of Oikko?"
        footer={<><Button onClick={() => setLeaving(false)}>Stay</Button><Button variant="primary" busy={busy} onClick={signOut}>Sign out</Button></>}>
        <div className="flex items-center gap-4">
          <div className="size-24 shrink-0"><JellyBlobMascot mood="wave" eyeStyle="v2" /></div>
          <p className="text-sm text-slate-600 dark:text-slate-300">Your lists, jobs and results stay saved in the workspace. Sign back in any time.</p>
        </div>
      </Dialog>
    </div>
  );
}
