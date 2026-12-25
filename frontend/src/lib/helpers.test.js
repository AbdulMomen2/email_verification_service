import assert from "node:assert/strict";
import test from "node:test";
import { countLines, guessEmailColumn, parseCsvPreview } from "./csv.js";
import { ago, creditLevel, duration, percent, primaryReason, rate, reason } from "./format.js";
import { errorMessage } from "./api.js";
import { parseCompany, parseEmails } from "./input.js";
import { isRootHash, parseRoute, withQuery } from "./router.js";

test("csv preview handles quotes, CRLF and BOM", () => {
  const text = '﻿Company,"Official Business Email"\r\n"Acme, Inc",a@example.org\r\nB,"b@example.org"\r\n';
  const { header, rows } = parseCsvPreview(text);
  assert.deepEqual(header, ["Company", "Official Business Email"]);
  assert.deepEqual(rows, [["Acme, Inc", "a@example.org"], ["B", "b@example.org"]]);
  assert.equal(countLines(text), 3);
});

test("email column guess prefers the header name, then the data", () => {
  assert.equal(guessEmailColumn(["Name", "Work Email"], []), "Work Email");
  assert.equal(guessEmailColumn(["Name", "Contact"], [["x", "a@example.org"]]), "Contact");
  assert.equal(guessEmailColumn(["Name"], [["x"]]), "");
});

test("routes parse sections, ids and tabs", () => {
  assert.deepEqual(parseRoute(""), { section: "find", id: null, tab: null, query: {} });
  assert.deepEqual(parseRoute("#/lists/abc/runs"), { section: "lists", id: "abc", tab: "runs", query: {} });
  assert.deepEqual(parseRoute("#/verify?status=valid&q=a%40b").query, { status: "valid", q: "a@b" });
  assert.equal(withQuery("#/verify?page=2&q=x", { page: "", status: "valid" }), "#/verify?q=x&status=valid");
  assert.equal(withQuery("#/verify?page=2", { page: "" }), "#/verify");
});

test("format helpers explain values", () => {
  assert.equal(percent(1, 4), "25.0%");
  assert.equal(percent(1, 0), "—");
  assert.equal(rate(0.01991), "1.99%");
  assert.equal(reason("SUPPRESSED_EMAIL"), "Address is blocked");
  assert.equal(reason("SOMETHING_NEW"), "Something new");
  assert.equal(primaryReason(["SYNTAX_OK", "MX_PRESENT", "MAILBOX_EVIDENCE_REQUIRED", "MAILBOX_UNCHECKED"]),
    "MAILBOX_EVIDENCE_REQUIRED");
  assert.equal(ago(new Date(Date.now() - 3 * 3600 * 1000).toISOString()), "3 hours ago");
});

test("finish estimates read as a range", () => {
  const text = (from, to) => duration({ minutes_from: from, minutes_to: to });
  assert.equal(text(0.1, 0.2), "Under a minute");
  assert.equal(text(0.8, 1.3), "About 1 to 2 minutes");
  assert.equal(text(40, 65), "About 40 to 65 minutes");
  assert.equal(text(61, 100), "About 1 to 2 hours");
  assert.equal(text(3000, 4300), "About 2 to 3 days");
});

test("a low balance is noticed before it is empty", () => {
  assert.deepEqual([0, 5, 20, 5000].map(creditLevel), ["empty", "low", "ok", "ok"]);
});

test("verifier helpers", async () => {
  const { jobSummary, planFor, providerLabel, stepDetail, statusMeta, subStatus, stepLabel } = await import("./verdict.js");
  assert.equal(statusMeta("valid").tone, "green");
  assert.equal(statusMeta("accept_all").label, "Accept-all");
  assert.equal(subStatus("catch_all_low_confidence"), "Accept-all domain, low confidence");
  assert.equal(subStatus("catch_all_confirmed"), "Accept-all domain, confirmed by a second opinion");
  assert.equal(stepLabel("second_opinion"), "Second opinion");
  assert.equal(statusMeta("brand_new").label, "brand new");
  assert.equal(subStatus("greylisted"), "The server asked to try again later");
  assert.equal(stepLabel("catch_all_control"), "Catch-all test");
  const plan = fields => Object.entries(planFor(fields)).filter(([, value]) => value).map(([key]) => key);
  assert.deepEqual(plan({ email: 1 }), ["verify"]);
  assert.deepEqual(plan({ full_name: 0, website: 2 }), ["find"]);
  assert.deepEqual(plan({ full_name: 0, email: 1 }), ["verify", "find"]);
  assert.deepEqual(plan({ first_name: 0, email: 1, domain: 2 }), ["verify", "find", "canIgnoreEmails"]);
  assert.deepEqual(plan({ full_name: 0, company: 1 }), ["find", "nameOnlyCompany"]);
  assert.deepEqual(plan({ full_name: 0, email: null }), []);
  assert.equal(jobSummary({ status: "paused", total: 10, processed: 4 }), "Paused at 4 of 10 rows");
  assert.equal(jobSummary({ status: "completed", total: 1, processed: 1, counts: { valid: 1 } }), "1 row, 1 valid");
  assert.equal(jobSummary({ status: "failed", total: 10, processed: 4 }), "Stopped at 4 of 10 rows");
  assert.equal(providerLabel("microsoft365"), "Microsoft 365");
  assert.equal(stepDetail("250 OK → MAILBOX_ACCEPTED"), "250 OK → Mailbox confirmed");
});

test("unfinished lookups are polled quickly, then slowly", async () => {
  const { pollDelay } = await import("./lookups.js");
  assert.ok(pollDelay(0) < pollDelay(50));
});

test("pasted emails are split, cleaned and deduplicated", () => {
  const parsed = parseEmails("Jane <jane@acme.com>, JANE@acme.com; mailto:bob@acme.com.\nnot-an-email");
  assert.deepEqual(parsed.emails, ["jane@acme.com", "bob@acme.com"]);
  assert.deepEqual([parsed.duplicates, parsed.ignored], [1, 2]);
  assert.deepEqual(parseEmails("").emails, []);
});

test("the company box recognises what was typed", () => {
  assert.deepEqual(parseCompany(" Acme.COM "), { field: "domain", value: "acme.com" });
  assert.deepEqual(parseCompany("https://www.acme.com/about"), { field: "website", value: "https://www.acme.com/about" });
  assert.equal(parseCompany("acme.com/contact").field, "website");
  assert.equal(parseCompany("info@acme.com").field, "email");
  assert.deepEqual(parseCompany("Acme Logistics, Inc."), { field: "company", value: "Acme Logistics, Inc." });
  assert.equal(parseCompany("  "), null);
});

test("request failures read as sentences", () => {
  assert.equal(errorMessage(422, [{ loc: ["body", "name"], msg: "Field required" }]), "name: Field required");
  assert.equal(errorMessage(409, "The job is no longer running"), "The job is no longer running");
  assert.match(errorMessage(500, "Internal Server Error"), /failed on the server/);
  assert.match(errorMessage(418), /418/);
});

test("only the bare root shows the public page", () => {
  for (const hash of ["", "#", "#/"]) assert.equal(isRootHash(hash), true, hash);
  for (const hash of ["#/find", "#/login", "#/signup?email=a%40b.co", "#/verify"]) assert.equal(isRootHash(hash), false, hash);
  assert.deepEqual(parseRoute("#/signup?email=a%40b.co").query, { email: "a@b.co" });
});

test("questions find the answer people mean", async () => {
  const { bestMatch } = await import("./ask.js");
  const questions = [
    { id: "send", q: "Do you send an email to check an address?", keys: "send sent email message spam bounce reputation smtp" },
    { id: "cost", q: "What does it cost?", keys: "cost costs price pricing expensive credit credits pay free plan" },
    { id: "speed", q: "How long does a list take?", keys: "long time fast speed minutes progress" },
    { id: "muse", q: "How do I connect Meta Muse?", keys: "muse meta connector custom skill" },
  ];
  assert.equal(bestMatch(questions, "how much does it cost?")?.id, "cost");
  assert.equal(bestMatch(questions, "Is it expensive")?.id, "cost");
  assert.equal(bestMatch(questions, "will my prospects get spam from you")?.id, "send");
  assert.equal(bestMatch(questions, "how many minutes for 5000 rows")?.id, "speed");
  assert.equal(bestMatch(questions, "connect with muse ai")?.id, "muse");
  assert.equal(bestMatch(questions, "how do I")?.id, undefined);
  assert.equal(bestMatch(questions, "weather in Paris"), null);
});

test("public page sections are part of the public page", async () => {
  const { isRootHash } = await import("./router.js");
  for (const hash of ["", "#", "#/", "#faq", "#/pricing"]) assert.equal(isRootHash(hash), true, hash);
  for (const hash of ["#/find", "#/login", "#nope"]) assert.equal(isRootHash(hash), false, hash);
});
