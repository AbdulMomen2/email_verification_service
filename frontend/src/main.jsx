import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./lib/api.js";
import { useRoute } from "./lib/router.js";
import Auth from "./pages/Auth.jsx";
import CampaignDetail from "./pages/CampaignDetail.jsx";
import Campaigns from "./pages/Campaigns.jsx";
import Evidence from "./pages/Evidence.jsx";
import Find from "./pages/Find.jsx";
import Health from "./pages/Health.jsx";
import Job from "./pages/Job.jsx";
import Jobs from "./pages/Jobs.jsx";
import Verify from "./pages/Verify.jsx";
import ListDetail from "./pages/ListDetail.jsx";
import Lists from "./pages/Lists.jsx";
import Overview from "./pages/Overview.jsx";
import RunDetail from "./pages/RunDetail.jsx";
import Runs from "./pages/Runs.jsx";
import Settings from "./pages/Settings.jsx";
import Suppression from "./pages/Suppression.jsx";
import { Empty, LinkButton, Loading, ToastProvider } from "./ui/kit.jsx";
import Shell from "./ui/Shell.jsx";
import "./styles.css";

function readTheme() {
  try {
    const saved = localStorage.getItem("oikko-theme");
    if (saved) return saved === "dark";
  } catch {
    /* storage unavailable */
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
}

function Page({ route, user, onUser, features }) {
  const { section, id, tab } = route;
  if (section === "verify" || (section === "overview" && !features.campaigns)) return <Verify />;
  if (section === "find") return <Find />;
  if (section === "jobs") return id ? <Job id={id} /> : <Jobs />;
  if (section === "health") return <Health />;
  if (section === "settings") return <Settings user={user} onUser={onUser} />;
  if (!features.campaigns) return <Empty title="Page not found" mood="hmm" action={<LinkButton href="#/verify" variant="primary">Verify emails</LinkButton>} />;
  if (section === "overview") return <Overview user={user} />;
  if (section === "lists") return id ? <ListDetail id={id} tab={tab || "contacts"} /> : <Lists />;
  if (section === "runs") return id ? <RunDetail id={id} /> : <Runs />;
  if (section === "evidence") return <Evidence />;
  if (section === "suppression") return <Suppression />;
  if (section === "campaigns") return id ? <CampaignDetail id={id} /> : <Campaigns />;
  return <Empty title="Page not found" mood="hmm" action={<LinkButton href="#/overview" variant="primary">Go to overview</LinkButton>} />;
}

function App() {
  const route = useRoute();
  const [user, setUser] = useState(undefined);
  const [dark, setDark] = useState(readTheme);
  const [features, setFeatures] = useState({ campaigns: false });

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    try { localStorage.setItem("oikko-theme", dark ? "dark" : "light"); } catch { /* ignore */ }
  }, [dark]);

  const loadUser = useCallback(async () => {
    try {
      setUser(await api("/me"));
      setFeatures(await api("/features").catch(() => ({ campaigns: false })));
    } catch {
      setUser(null);
    }
  }, []);

  useEffect(() => {
    loadUser();
    const signedOut = () => setUser(null);
    window.addEventListener("oikko:signed-out", signedOut);
    return () => window.removeEventListener("oikko:signed-out", signedOut);
  }, [loadUser]);

  if (user === undefined) return <Loading label="Opening your workspace…" />;
  if (user === null) return <Auth onSignedIn={loadUser} />;
  async function logout() {
    await api("/auth/logout", { method: "POST" });
    setUser(null);
    window.location.hash = "#/verify";
  }
  return (
    <Shell user={user} features={features} section={route.section} dark={dark} onTheme={() => setDark(value => !value)} onLogout={logout}>
      <Page route={route} user={user} onUser={loadUser} features={features} />
    </Shell>
  );
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <ToastProvider><App /></ToastProvider>
  </StrictMode>,
);
