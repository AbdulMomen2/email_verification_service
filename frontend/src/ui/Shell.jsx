import { Activity, Ban, ChartNoAxesColumn, CircleCheck, LogOut, Moon, Search, Send, Settings as SettingsIcon, Sun, TableProperties } from "lucide-react";
import { api } from "../lib/api.js";
import { ConnectionBar, HealthContext, ServiceBar } from "./connection.jsx";
import { cx, Menu, useLoad, useToast } from "./kit.jsx";

const NAV = [
  ["find", "Find", Search],
  ["verify", "Verify", CircleCheck],
  ["jobs", "Lists", TableProperties],
  ["suppression", "Blocked", Ban],
  ["usage", "Usage", ChartNoAxesColumn],
];

// The campaign add-on (OIKKO_FEATURE_CAMPAIGNS).
export const CAMPAIGN_NAV = [["overview", "Overview"], ["lists", "Contact lists"], ["runs", "Runs"], ["evidence", "Evidence"], ["campaigns", "Campaigns"]];
const CAMPAIGN = new Set(CAMPAIGN_NAV.map(([key]) => key));

export const initials = name => (name || "").trim().split(/\s+/).slice(0, 2).map(part => [...part][0]).join("").toUpperCase() || "?";

const RAIL = "flex min-w-0 flex-1 flex-col items-center gap-1 rounded-lg py-1.5 text-[11px] font-medium transition-colors lg:w-[60px] lg:flex-none";

export default function Shell({ user, features = {}, section, dark, onTheme, onLogout, children }) {
  const toast = useToast();
  const { data: health, error, reload } = useLoad(() => api("/svc/probe/health"), []);
  const unhealthy = error || (health && (!health.ready || health.mode !== "live"));
  const nav = features.campaigns ? [...NAV, ["overview", "Campaigns", Send]] : NAV;
  async function signOut() {
    try { await onLogout(); } catch (failure) { toast.error(`You are still signed in. ${failure.message}`); }
  }
  const account = up => (
    <Menu up={up} align={up ? "left" : "right"} label="Account"
      items={[
        { heading: user.name, detail: user.email },
        { label: "Settings", icon: SettingsIcon, href: "#/settings" },
        { label: "System status", icon: Activity, href: "#/health" },
        { label: dark ? "Light theme" : "Dark theme", icon: dark ? Sun : Moon, onSelect: onTheme },
        { label: "Sign out", icon: LogOut, onSelect: signOut },
      ]}>
      {props => (
        <button type="button" aria-label={`Account: ${user.name}`} title={user.name} {...props}
          className="relative flex size-9 items-center justify-center rounded-lg bg-raised text-xs font-semibold text-ink">
          {initials(user.name)}
          {unhealthy && <span className="absolute -right-0.5 -top-0.5 size-2.5 rounded-full border-2 border-panel bg-amber-500"><span className="sr-only">System status needs attention</span></span>}
        </button>
      )}
    </Menu>
  );
  return (
    <HealthContext.Provider value={{ health, error, reload }}>
      <a href="#main" onClick={event => { event.preventDefault(); document.getElementById("main")?.focus(); }}
        className="sr-only z-50 rounded-lg bg-brand-600 px-3 py-2 text-white focus:not-sr-only focus:fixed focus:left-2 focus:top-2">Skip to content</a>
      <div className="flex h-dvh flex-col">
        <ConnectionBar />
        <ServiceBar />
        <div className="flex min-h-0 flex-1 flex-col-reverse lg:flex-row">
          <div className="flex shrink-0 items-center gap-1 border-t border-line bg-panel px-2 py-1 pb-[max(0.25rem,env(safe-area-inset-bottom))] lg:w-[72px] lg:flex-col lg:border-r lg:border-t-0 lg:px-0 lg:py-3">
            <a href="#/find" aria-label={`Oikko, ${user.workspace_name}`} title={user.workspace_name} className="mb-3 hidden size-9 items-center justify-center rounded-lg bg-brand-600 text-base font-bold text-white lg:flex" translate="no">O</a>
            <nav aria-label="Main" className="flex min-w-0 flex-1 gap-1 lg:flex-col">
              {nav.map(([key, label, Icon]) => {
                const current = key === "overview" ? CAMPAIGN.has(section) : section === key;
                return (
                  <a key={key} href={`#/${key}`} aria-current={current ? "page" : undefined}
                    className={cx(RAIL, current ? "bg-raised text-ink" : "text-muted hover:bg-raised hover:text-ink")}>
                    <Icon className="size-[18px]" aria-hidden="true" /><span className="max-w-full truncate">{label}</span>
                  </a>
                );
              })}
            </nav>
            <div className="hidden lg:block">{account(true)}</div>
          </div>
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <div className="flex h-12 shrink-0 items-center justify-between border-b border-line px-4 lg:hidden">
              <span className="truncate text-sm font-semibold">{user.workspace_name}</span>{account(false)}
            </div>
            <main id="main" tabIndex={-1} className="min-h-0 flex-1 outline-none">{children}</main>
          </div>
          <div id="side" className="contents" />
        </div>
      </div>
    </HealthContext.Provider>
  );
}

// A page that scrolls as a whole (settings, usage, the campaign add-on).
export function ScrollPage({ section, children }) {
  return (
    <div className="h-full overflow-y-auto">
      {CAMPAIGN.has(section) && (
        <nav aria-label="Campaigns" className="sticky top-0 z-10 flex gap-5 overflow-x-auto border-b border-line bg-canvas px-4 lg:px-8">
          {CAMPAIGN_NAV.map(([key, label]) => (
            <a key={key} href={`#/${key}`} aria-current={section === key ? "page" : undefined}
              className={cx("-mb-px whitespace-nowrap border-b-2 py-3 text-sm font-medium", section === key ? "border-brand-500 text-ink" : "border-transparent text-muted hover:text-ink")}>{label}</a>
          ))}
        </nav>
      )}
      <div className="mx-auto max-w-6xl px-4 py-6 lg:px-8">{children}</div>
    </div>
  );
}

// Input on the left, results on the right; stacked on small screens.
export function SplitPage({ panel, panelLabel, children }) {
  return (
    <div className="flex h-full flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      <section aria-label={panelLabel} className="shrink-0 border-b border-line bg-panel lg:w-[300px] lg:overflow-y-auto lg:border-b-0 lg:border-r">{panel}</section>
      <div className="flex min-h-[28rem] min-w-0 flex-1 flex-col lg:min-h-0">{children}</div>
    </div>
  );
}
