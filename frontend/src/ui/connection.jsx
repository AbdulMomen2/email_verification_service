import { WifiOff } from "lucide-react";
import { createContext, useContext, useEffect, useState } from "react";
import { api, reportConnection } from "../lib/api.js";
import { Button } from "./kit.jsx";

// Shown while the server can't be reached. Pages reload themselves once it answers again.
export function ConnectionBar() {
  const [down, setDown] = useState(false);
  const [trying, setTrying] = useState(false);
  async function retry() {
    setTrying(true);
    try {
      await api("/features");
      reportConnection(true);
    } catch (error) {
      if (error.status) reportConnection(true); // an answer, even an error, is a connection
    } finally {
      setTrying(false);
    }
  }
  useEffect(() => {
    const changed = event => {
      setDown(!event.detail);
      if (event.detail) window.dispatchEvent(new Event("oikko:reconnected"));
    };
    const lost = () => reportConnection(false);
    window.addEventListener("oikko:connection", changed);
    window.addEventListener("offline", lost);
    window.addEventListener("online", retry);
    return () => {
      window.removeEventListener("oikko:connection", changed);
      window.removeEventListener("offline", lost);
      window.removeEventListener("online", retry);
    };
  }, []);
  useEffect(() => {
    if (!down) return undefined;
    const timer = setInterval(retry, 5000);
    return () => clearInterval(timer);
  }, [down]);
  if (!down) return null;
  return (
    <div role="alert" className="flex shrink-0 items-center justify-center gap-3 bg-rose-600 px-4 py-1.5 text-[13px] text-white">
      <WifiOff className="size-4 shrink-0" aria-hidden="true" />
      <span>No connection to Oikko. What you see may be out of date.</span>
      <Button size="sm" variant="ghost" className="h-7 text-white hover:bg-rose-700 hover:text-white" busy={trying} onClick={retry}>Try now</Button>
    </div>
  );
}

// Whether mailbox checks work on this server; shared by the shell and the pages.
export const HealthContext = createContext({ health: null, error: null, reload: () => {} });
export const useHealth = () => useContext(HealthContext);

const WARNING = {
  fixture: "Test mode: mailbox checks go to a sample server, so real addresses come back as invalid.",
  offline: "Mailbox checks are off on this server. Only syntax and domain checks run, so most results stay unknown.",
};

export function ServiceBar() {
  const { health } = useHealth();
  const text = health && (WARNING[health.mode] || (!health.ready && "Mailbox checks are failing on this server, so many results will be unknown."));
  if (!text) return null;
  return (
    <div role="status" className="shrink-0 border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-[13px] text-amber-900 dark:text-amber-200">
      {text} <a href="#/health" className="font-medium underline underline-offset-2">Mail health</a>
    </div>
  );
}
