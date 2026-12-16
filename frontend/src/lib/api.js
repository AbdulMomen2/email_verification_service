// Same-origin client for /api/app. The session lives in an HttpOnly cookie.
const BASE = "/api/app";
const TIMEOUT_MS = 100_000; // just over the server's own 90 s limit

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status; // 0 = the server could not be reached
  }
}

const FALLBACK = {
  0: "Can’t reach Oikko. Check your connection; nothing was changed.",
  402: "There are not enough credits for this.",
  403: "You don’t have access to this.",
  404: "This no longer exists. It may have been deleted.",
  408: "The upload took too long. Try again on a faster connection.",
  413: "This file is too large. The limit is 64 MB.",
  429: "Too many requests. Wait a minute, then try again.",
  500: "Something failed on the server. Try again; if it keeps happening, check the server log.",
  502: "The server is restarting. Try again in a moment.",
  503: "The service or its database is unavailable. Try again in a moment.",
  504: "The check took too long. Use a list for large batches.",
};

export function errorMessage(status, detail) {
  if (typeof detail === "string" && detail && detail !== "Not Found" && detail !== "Internal Server Error") return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail.map(item => {
      const field = item.loc?.filter(part => typeof part === "string" && part !== "body").at(-1);
      const text = (item.msg || "").replace(/^Value error, /, "");
      return field ? `${field.replaceAll("_", " ")}: ${text}` : text;
    }).join("; ");
  }
  return FALLBACK[status] || `The request failed (${status}). Try again.`;
}

let online = true;
export function reportConnection(value) {
  if (online === value) return;
  online = value;
  window.dispatchEvent(new CustomEvent("oikko:connection", { detail: value }));
}

async function send(url, options) {
  let response;
  try {
    response = await fetch(url, { credentials: "same-origin", signal: AbortSignal.timeout(TIMEOUT_MS), ...options });
  } catch (error) {
    if (error.name === "TimeoutError") throw new ApiError(504, FALLBACK[504]);
    reportConnection(false);
    throw new ApiError(0, FALLBACK[0]);
  }
  reportConnection(true);
  if (response.ok) return response;
  let detail;
  try {
    detail = (await response.json()).detail;
  } catch {
    /* not JSON: use the message for the status */
  }
  throw new ApiError(response.status, errorMessage(response.status, detail));
}

function target(path, query) {
  const url = new URL(BASE + path, window.location.origin);
  for (const [key, value] of Object.entries(query || {})) {
    if (value !== undefined && value !== null && value !== "") url.searchParams.set(key, value);
  }
  return url;
}

function signedOut(error, path) {
  if (error.status === 401 && path !== "/me" && !path.startsWith("/auth/")) {
    window.dispatchEvent(new Event("oikko:signed-out"));
  }
  return error;
}

export async function api(path, { method = "GET", body, query, csv, raw } = {}) {
  const headers = { "X-Oikko-Client": "web" };
  let payload;
  if (raw !== undefined) {
    headers["Content-Type"] = "application/octet-stream";
    payload = raw;
  } else if (csv !== undefined) {
    headers["Content-Type"] = "text/csv";
    payload = csv;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  try {
    const response = await send(target(path, query), { method, headers, body: payload });
    return response.status === 204 ? null : await response.json();
  } catch (error) {
    throw signedOut(error, path);
  }
}

// Downloads go through fetch so a failure is shown instead of saved as a broken file.
export async function download(path, fallbackName, query) {
  let response;
  try {
    response = await send(target(path, query), {});
  } catch (error) {
    throw signedOut(error, path);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = /filename="([^"]+)"/.exec(disposition)?.[1] || fallbackName;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
