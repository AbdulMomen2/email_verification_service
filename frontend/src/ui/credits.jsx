import { Coins } from "lucide-react";
import { createContext, useContext, useEffect } from "react";
import { api } from "../lib/api.js";
import { creditLevel, number } from "../lib/format.js";
import { cx, LinkButton, useLoad } from "./kit.jsx";

const CHANGED = "oikko:credits";
// Anything that may have used a credit calls this, and every balance on screen follows.
export const creditsChanged = () => window.dispatchEvent(new Event(CHANGED));

const CreditsContext = createContext({ credits: null, error: null });
export const useCredits = () => useContext(CreditsContext);

export function CreditsProvider({ children }) {
  const { data, error, reload } = useLoad(() => api("/svc/credits"), []);
  useEffect(() => {
    window.addEventListener(CHANGED, reload);
    window.addEventListener("focus", reload);
    return () => { window.removeEventListener(CHANGED, reload); window.removeEventListener("focus", reload); };
  }, [reload]);
  return <CreditsContext.Provider value={{ credits: data, error, reload }}>{children}</CreditsContext.Provider>;
}

// The balance in the navigation.
export function CreditsLink({ className }) {
  const { credits } = useCredits();
  if (!credits?.enforced) return null;
  const level = creditLevel(credits.available);
  const short = Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(credits.available);
  return (
    <a href="#/settings/credits" aria-label={`${number(credits.available)} credits left`} title={`${number(credits.available)} credits left${credits.held ? `, ${number(credits.held)} set aside for running checks` : ""}`}
      className={cx("flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold tabular-nums transition-colors hover:bg-raised", { empty: "text-rose-600 dark:text-rose-400", low: "text-amber-700 dark:text-amber-300", ok: "text-ink" }[level], className)}>
      <Coins className="size-4" aria-hidden="true" />{short}
    </a>
  );
}

// Only shown when the operator has set an address for it.
export function AddCredits({ size = "sm" }) {
  const { credits } = useCredits();
  if (!credits?.contact) return null;
  const href = credits.contact.includes("@") ? `mailto:${credits.contact}` : credits.contact;
  return <LinkButton size={size} href={href}>Add credits</LinkButton>;
}
