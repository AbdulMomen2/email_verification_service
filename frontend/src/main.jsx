import { Component, lazy, StrictMode, Suspense, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./lib/api.js";
import { isRootHash, parseRoute, PUBLIC_SECTIONS, useRoute } from "./lib/router.js";
import Auth from "./pages/Auth.jsx";
const Admin = lazy(() => import("./pages/Admin.jsx"));
const CampaignDetail = lazy(() => import("./pages/CampaignDetail.jsx"));
const Campaigns = lazy(() => import("./pages/Campaigns.jsx"));
const Evidence = lazy(() => import("./pages/Evidence.jsx"));
const Find = lazy(() => import("./pages/Find.jsx"));
const Health = lazy(() => import("./pages/Health.jsx"));
const Jobs = lazy(() => import("./pages/Jobs.jsx"));
import Landing from "./pages/Landing.jsx";
const ListDetail = lazy(() => import("./pages/ListDetail.jsx"));
const Lists = lazy(() => import("./pages/Lists.jsx"));
const Overview = lazy(() => import("./pages/Overview.jsx"));
const RunDetail = lazy(() => import("./pages/RunDetail.jsx"));
const Runs = lazy(() => import("./pages/Runs.jsx"));
const Settings = lazy(() => import("./pages/Settings.jsx"));
const Suppression = lazy(() => import("./pages/Suppression.jsx"));
const Usage = lazy(() => import("./pages/Usage.jsx"));
const Verify = lazy(() => import("./pages/Verify.jsx"));
// The signed-in app loads only after sign-in, so the public page stays small.
const Shell = lazy(() => import("./ui/Shell.jsx"));
const ScrollPage = lazy(() => import("./ui/Shell.jsx").then(module => ({ default: module.ScrollPage })));
import { Button, Empty, LinkButton, Loading, ToastProvider } from "./ui/kit.jsx";
import "./styles.css";

const TITLES = {
  find: "Find", verify: "Verify", jobs: "Lists", suppression: "Blocked", usage: "Usage", health: "Mail health", settings: "Settings", admin: "Super-admin",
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
  if (section === "admin" && user?.superadmin) page = <Admin />;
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

  // Signed-out visitors at the root see the public page; any other address asks them to sign in.
  const atRoot = isRootHash(window.location.hash);
  // A section link (/#faq, /#pricing) shows the public page to everyone.
  const section = PUBLIC_SECTIONS.includes(window.location.hash.replace(/^#\/?/, ""));
  const publicPage = atRoot && !expired && (user === null || section);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark && !publicPage);
    document.querySelector("meta[name=theme-color]")?.setAttribute("content", dark ? "#151518" : "#ffffff");
    try { localStorage.setItem("oikko.theme", dark ? "dark" : "light"); } catch { /* storage is blocked */ }
  }, [dark, publicPage]);

  useEffect(() => {
    if (publicPage) document.title = "Oikko · Find and verify work emails";
    else document.title = `${user ? TITLES[route.section] || "Not found" : route.section === "signup" ? "Sign up" : "Sign in"} · Oikko`;
  }, [route.section, user, publicPage]);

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
    // At the root, the public page shows at once (it is also in the HTML); a signed-in
    // visitor moves on to the app as soon as /me answers.
    if (atRoot && !failed) return <Landing />;
    return failed
      ? <div className="flex h-dvh items-center justify-center"><Empty title="Oikko isn’t responding" action={<Button variant="primary" onClick={loadUser}>Try again</Button>}>{failed.message}</Empty></div>
      : <div className="flex h-dvh items-center justify-center"><Loading label="Opening your workspace…" /></div>;
  }
  if (publicPage) return <Landing />;
  if (user === null) return <Auth key={route.section} onSignedIn={signedIn} expired={expired} failed={failed} signup={route.section === "signup"} email={route.query.email || ""} />;
  async function signedIn() {
    await loadUser();
    // From the public page's sign-in and sign-up addresses, go on to the app.
    if (["login", "signup"].includes(parseRoute(window.location.hash).section)) window.location.hash = "#/find";
  }
  async function logout() {
    await api("/auth/logout", { method: "POST" });
    setExpired(false);
    setUser(null);
    window.location.hash = "#/";
  }
  return (
    <Suspense fallback={<div className="flex h-dvh items-center justify-center"><Loading label="Opening your workspace…" /></div>}>
    <Shell user={user} features={features} section={route.section} openId={route.id} dark={dark} onTheme={() => setDark(value => !value)} onLogout={logout}>
      <PageBoundary page={`${route.section}/${route.id}`}><Suspense fallback={<Loading label="Loading…" />}><Page route={route} user={user} onUser={loadUser} features={features} /></Suspense></PageBoundary>
    </Shell>
    </Suspense>
  );
}

createRoot(document.getElementById("root")).render(<StrictMode><ToastProvider><App /></ToastProvider></StrictMode>);
