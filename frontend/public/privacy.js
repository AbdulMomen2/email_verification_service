// The privacy page's request form: stored on the server, answered by a person by email.
const form = document.getElementById("privacy-form");
const result = document.getElementById("privacy-result");
const show = (text, ok) => { result.textContent = text; result.className = `note ${ok ? "ok" : "bad"}`; };
form.addEventListener("submit", async event => {
  event.preventDefault();
  const email = form.email.value.trim();
  if (!/^\S+@\S+\.\S+$/.test(email)) { show("Enter your email address, like name@company.com.", false); form.email.focus(); return; }
  const button = form.querySelector("button");
  button.disabled = true;
  button.textContent = "Sending…";
  try {
    const response = await fetch("/api/app/auth/request-access", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Oikko-Client": "web" },
      body: JSON.stringify({ kind: "privacy", email, note: `${form.what.value}. ${form.note.value}`.trim(), website: form.website.value }),
    });
    if (response.ok) {
      form.reset();
      show(`Request sent. The answer will come to ${email} within 30 days.`, true);
    } else {
      const detail = (await response.json().catch(() => ({}))).detail;
      show(typeof detail === "string" ? detail : response.status === 429 ? "Too many requests. Wait 15 minutes and try again." : "The request could not be sent. Try again in a moment.", false);
    }
  } catch {
    show("Can’t reach Oikko. Check your connection and try again.", false);
  } finally {
    button.disabled = false;
    button.textContent = "Send request";
  }
});
