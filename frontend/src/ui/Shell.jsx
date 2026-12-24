import { Activity, Ban, ShieldCheck, ChartNoAxesColumn, CircleCheck, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Search, Send, Settings as SettingsIcon, Sun, TableProperties } from "lucide-react";
import { api } from "../lib/api.js";
import { initials } from "./marks.jsx";
import { ListNotices } from "./listActions.jsx";
import { ConnectionBar, HealthContext, ServiceBar } from "./connection.jsx";
import { CreditsLink, CreditsProvider } from "./credits.jsx";
import { cx, IconButton, Menu, useLoad, useSetting, useToast } from "./kit.jsx";

const NAV = [
  ["find", "Find", Search],
  ["verify", "Verify", CircleCheck],
  ["jobs", "Lists", TableProperties],
  ["suppression", "Blocked", Ban],
  ["health", "Health", Activity, "hidden lg:flex"],
  ["usage", "Usage", ChartNoAxesColumn],
];

// The campaign add-on (OIKKO_FEATURE_CAMPAIGNS).
export const CAMPAIGN_NAV = [["overview", "Overview"], ["lists", "Contact lists"], ["runs", "Runs"], ["evidence", "Evidence"], ["campaigns", "Campaigns"]];
const CAMPAIGN = new Set(CAMPAIGN_NAV.map(([key]) => key));


const RAIL = "min-w-0 flex-1 flex-col items-center gap-1 rounded-lg py-1.5 text-[11px] font-medium transition-colors lg:w-[60px] lg:flex-none";

export default function Shell({ user, features = {}, section, openId, dark, onTheme, onLogout, children }) {
  const toast = useToast();
  const { data: health, error, reload } = useLoad(() => api("/svc/probe/health"), []);
  const unhealthy = error || (health && (!health.ready || health.mode !== "live"));
  const nav = features.campaigns ? [...NAV, ["overview", "Campaigns", Send]] : NAV;
  async function signOut() {
    try { await onLogout(); } catch (failure) { toast.error(`You are still signed in. ${failure.message}`); }
  }
  const account = (
    <Menu label="Account"
      items={[
        { heading: user.name, detail: user.email },
        { label: "Settings", icon: SettingsIcon, href: "#/settings" },
        { label: "Mail health", icon: Activity, href: "#/health" },
        ...(user.superadmin ? [{ label: "Super-admin", icon: ShieldCheck, href: "#/admin" }] : []),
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
    <HealthContext.Provider value={{ health, error, reload }}><CreditsProvider>
      <a href="#main" onClick={event => { event.preventDefault(); document.getElementById("main")?.focus(); }}
        className="sr-only z-50 rounded-lg bg-brand-600 px-3 py-2 text-white focus:not-sr-only focus:fixed focus:left-2 focus:top-2">Skip to content</a>
      <div className="flex h-dvh flex-col">
        <ConnectionBar />
        <ServiceBar />
        <div className="flex min-h-0 flex-1 flex-col-reverse lg:flex-row">
          <div className="flex shrink-0 items-center gap-1 border-t border-line bg-panel px-2 py-1 pb-[max(0.25rem,env(safe-area-inset-bottom))] lg:w-[72px] lg:flex-col lg:border-r lg:border-t-0 lg:px-0 lg:py-3">
            <a href="#/find" aria-label={`Oikko, ${user.workspace_name}`} title={user.workspace_name} className="mb-3 hidden size-9 items-center justify-center rounded-lg bg-brand-600 text-base font-bold text-white lg:flex" translate="no">O</a>
            <nav aria-label="Main" className="flex min-w-0 flex-1 gap-1 lg:flex-col">
              {nav.map(([key, label, Icon, visible = "flex"]) => {
                const current = key === "overview" ? CAMPAIGN.has(section) : section === key;
                return (
                  <a key={key} href={`#/${key}`} aria-current={current ? "page" : undefined}
                    className={cx(RAIL, visible, current ? "bg-raised text-ink" : "text-muted hover:bg-raised hover:text-ink")}>
                    <Icon className="size-[18px]" aria-hidden="true" /><span className="max-w-full truncate">{label}</span>
                  </a>
                );
              })}
            </nav>
            <div className="hidden flex-col items-center gap-2 lg:flex"><CreditsLink className="px-1" />{account}</div>
          </div>
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <div className="flex h-12 shrink-0 items-center justify-between border-b border-line px-4 lg:hidden">
              <span className="truncate text-sm font-semibold">{user.workspace_name}</span><span className="flex shrink-0 items-center gap-2"><CreditsLink />{account}</span>
            </div>
            <main id="main" tabIndex={-1} className="min-h-0 flex-1 outline-none">{children}</main>
          </div>
          <div id="side" className="contents" />
          <ListNotices section={section} openId={openId} />
        </div>
      </div>
    </CreditsProvider></HealthContext.Provider>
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

// Input on the left, results on the right; stacked on small screens. The left side can be
// hidden on wide screens, and stays hidden until it is opened again.
export function SplitPage({ title, action, panel, children }) {
  const [hidden, setHidden] = useSetting("panel-hidden", false);
  return (
    <div className="flex h-full flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      {hidden && <div className="hidden shrink-0 border-r border-line bg-panel p-2 pt-4 lg:block"><IconButton label={`Show ${title.toLowerCase()}`} icon={PanelLeftOpen} onClick={() => setHidden(false)} /></div>}
      <section aria-label={title} className={cx("flex shrink-0 flex-col border-b border-line bg-panel lg:w-[300px] lg:border-b-0 lg:border-r", hidden && "lg:hidden")}>
        <div className="flex h-16 shrink-0 items-center justify-between gap-1 pl-4 pr-2">
          <h1 className="min-w-0 flex-1 truncate text-base font-semibold">{title}</h1>{action}
          <span className="hidden lg:contents"><IconButton label="Hide this panel" icon={PanelLeftClose} onClick={() => setHidden(true)} /></span>
        </div>
        {panel}
      </section>
      <div className="relative flex min-h-[36rem] min-w-0 flex-1 flex-col lg:min-h-0">{children}</div>
    </div>
  );
}
