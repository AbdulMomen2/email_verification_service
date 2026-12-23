import { api } from "./api.js";

// Requests from the public site (to be invited, a question, or about one's own data) are
// stored on the server and answered by a person. `website` is a field people never see.
export function sendRequest({ kind = "access", email, note = "", website = "" }) {
  return api("/auth/request-access", { method: "POST", body: { kind, email: email.trim(), note, website } });
}

// Every "Request access" button on the public page leads to the one form at the top.
export function focusRequest() {
  const input = document.getElementById("landing-email");
  if (!input) return;
  input.scrollIntoView({ behavior: "smooth", block: "center" });
  input.focus({ preventScroll: true });
}
