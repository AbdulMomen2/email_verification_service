import { Component, StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./lib/api.js";
import { useRoute } from "./lib/router.js";
import Auth from "./pages/Auth.jsx";
import CampaignDetail from "./pages/CampaignDetail.jsx";
import Campaigns from "./pages/Campaigns.jsx";
import Evidence from "./pages/Evidence.jsx";
import Find from "./pages/Find.jsx";
import Health from "./pages/Health.jsx";
import Jobs from "./pages/Jobs.jsx";
import ListDetail from "./pages/ListDetail.jsx";
import Lists from "./pages/Lists.jsx";
import Overview from "./pages/Overview.jsx";
import RunDetail from "./pages/RunDetail.jsx";
import Runs from "./pages/Runs.jsx";
import Settings from "./pages/Settings.jsx";
import Suppression from "./pages/Suppression.jsx";
import Usage from "./pages/Usage.jsx";
import Verify from "./pages/Verify.jsx";
import { Button, Empty, LinkButton, Loading, ToastProvider } from "./ui/kit.jsx";
import Shell, { ScrollPage } from "./ui/Shell.jsx";
import "./styles.css";

const TITLES = {
  find: "Find", verify: "Verify", jobs: "Lists", suppression: "Blocked", usage: "Usage", health: "Mail health", settings: "Settings",
  overview: "Campaigns", lists: "Contact lists", runs: "Runs", evidence: "Evidence", campaigns: "Campaigns",
};

function readTheme() {
  try {
    return localStorage.getItem("oikko.theme") !== "light";
  } catch {
    return true; // storage is blocked
  }
}

// A failure in one page must not take the navigation down with it.
class PageBoundary extends Component {
  state = { error: null };
  static getDerivedStateFromError(error) { return { error }; }
  componentDidUpdate(previous) {
    if (previous.page !== this.props.page && this.state.error) this.setState({ error: null });
  }
  render() {
    if (!this.state.error) return this.props.children;
    return <Empty title="This page stopped working" action={<Button variant="primary" onClick={() => window.location.reload()}>Reload the page</Button>}>Your data is saved on the server. ({this.state.error.message})</Empty>;
  }
}

function Page({ route, user, onUser, features }) {
  const { section, id, tab } = route;
  if (section === "find") return <Find route={route} />;
  if (section === "verify") return <Verify route={route} />;
  if (section === "jobs") return <Jobs route={route} />;
  let page = null;
  if (section === "suppression") page = <Suppression />;
  if (section === "usage") page = <Usage route={route} />;
  if (section === "health") page = <Health route={route} />;
  if (section === "settings") page = <Settings route={route} user={user} onUser={onUser} features={features} />;
  if (features.campaigns) {
    if (section === "overview") page = <Overview />;
    if (section === "lists") page = id ? <ListDetail id={id} tab={tab || "contacts"} /> : <Lists />;
    if (section === "runs") page = id ? <RunDetail id={id} /> : <Runs />;
    if (section === "evidence") page = <Evidence />;
    if (section === "campaigns") page = id ? <CampaignDetail id={id} /> : <Campaigns />;
  }
  return <ScrollPage section={section}>{page || <Empty title="There is no page at this address" action={<LinkButton href="#/find">Go to Find</LinkButton>} />}</ScrollPage>;
}

function App() {
  const route = useRoute();
  const [user, setUser] = useState(undefined);
  const [failed, setFailed] = useState(null);
  const [expired, setExpired] = useState(false);
  const [dark, setDark] = useState(readTheme);
  const [features, setFeatures] = useState({ campaigns: false });

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    document.querySelector("meta[name=theme-color]")?.setAttribute("content", dark ? "#151518" : "#ffffff");
    try { localStorage.setItem("oikko.theme", dark ? "dark" : "light"); } catch { /* storage is blocked */ }
  }, [dark]);

  useEffect(() => { document.title = `${user ? TITLES[route.section] || "Not found" : "Sign in"} · Oikko`; }, [route.section, user]);

  const loadUser = useCallback(async () => {
    setFailed(null);
    try {
      const me = await api("/me");
      setFeatures(await api("/features"));
      setUser(me);
      setExpired(false);
    } catch (error) {
      // Only "not signed in" leads to the sign-in form; an outage says so.
      if (error.status === 401) setUser(null);
      else setFailed(error);
    }
  }, []);

  useEffect(() => {
    loadUser();
    const signedOut = () => { setExpired(true); setUser(null); };
    window.addEventListener("oikko:signed-out", signedOut);
    return () => window.removeEventListener("oikko:signed-out", signedOut);
  }, [loadUser]);

  if (user === undefined) {
    return failed
      ? <div className="flex h-dvh items-center justify-center"><Empty title="Oikko isn’t responding" action={<Button variant="primary" onClick={loadUser}>Try again</Button>}>{failed.message}</Empty></div>
      : <div className="flex h-dvh items-center justify-center"><Loading label="Opening your workspace…" /></div>;
  }
  if (user === null) return <Auth onSignedIn={loadUser} expired={expired} failed={failed} />;
  async function logout() {
    await api("/auth/logout", { method: "POST" });
    setExpired(false);
    setUser(null);
    window.location.hash = "#/find";
  }
  return (
    <Shell user={user} features={features} section={route.section} openId={route.id} dark={dark} onTheme={() => setDark(value => !value)} onLogout={logout}>
      <PageBoundary page={`${route.section}/${route.id}`}><Page route={route} user={user} onUser={loadUser} features={features} /></PageBoundary>
    </Shell>
  );
}

createRoot(document.getElementById("root")).render(<StrictMode><ToastProvider><App /></ToastProvider></StrictMode>);
