import { useEffect, useState } from "react";

// Hash routes with a query: #/verify?status=valid&page=2. Filters, pages and the open
// result live in the URL, so reload, back and shared links keep the view.
export function parseRoute(hash) {
  const [path, search = ""] = (hash || "").replace(/^#\/?/, "").split("?");
  const [section = "find", id = null, tab = null] = path.split("/").filter(Boolean);
  return { section, id, tab, query: Object.fromEntries(new URLSearchParams(search)) };
}

// The site's root, where signed-out visitors see the public page.
// Sections of the public page: /#faq or /#pricing open it there, not the sign-in form.
export const PUBLIC_SECTIONS = ["demo", "steps", "agents", "pricing", "faq"];
export const isRootHash = hash => ["", "#", "#/"].includes(hash || "") || PUBLIC_SECTIONS.includes((hash || "").replace(/^#\/?/, ""));

export function withQuery(hash, patch) {
  const [path, search = ""] = (hash || "#/find").split("?");
  const params = new URLSearchParams(search);
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === null || value === "") params.delete(key);
    else params.set(key, value);
  }
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const update = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return route;
}

export const go = path => {
  window.location.hash = path;
};

export function setQuery(patch, { replace = true } = {}) {
  const next = withQuery(window.location.hash, patch);
  if (next === window.location.hash) return;
  if (replace) {
    window.history.replaceState(null, "", next);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } else window.location.hash = next;
}
