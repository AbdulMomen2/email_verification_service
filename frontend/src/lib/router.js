import { useEffect, useState } from "react";

// Hash routes: #/lists, #/lists/<id>, #/runs/<id>, #/campaigns/<id>, ...
export function parseRoute(hash) {
  const path = (hash || "").replace(/^#\/?/, "").split("?")[0];
  const [section = "overview", id = null, tab = null] = path.split("/").filter(Boolean);
  return { section, id, tab };
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const update = () => {
      setRoute(parseRoute(window.location.hash));
      window.scrollTo({ top: 0 });
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return route;
}

export const go = path => {
  window.location.hash = path;
};
