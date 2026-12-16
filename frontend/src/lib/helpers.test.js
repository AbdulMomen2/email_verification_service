import assert from "node:assert/strict";
import test from "node:test";
import { countLines, guessEmailColumn, parseCsvPreview } from "./csv.js";
import { ago, percent, primaryReason, rate, reason } from "./format.js";
import { parseRoute } from "./router.js";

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
  assert.deepEqual(parseRoute(""), { section: "overview", id: null, tab: null });
  assert.deepEqual(parseRoute("#/lists/abc/runs"), { section: "lists", id: "abc", tab: "runs" });
});

test("format helpers explain values", () => {
  assert.equal(percent(1, 4), "25.0%");
  assert.equal(percent(1, 0), "—");
  assert.equal(rate(0.01991), "1.99%");
  assert.equal(reason("SUPPRESSED_EMAIL"), "On the suppression list");
  assert.equal(reason("SOMETHING_NEW"), "Something new");
  assert.equal(primaryReason(["SYNTAX_OK", "MX_PRESENT", "MAILBOX_EVIDENCE_REQUIRED", "MAILBOX_UNCHECKED"]),
    "MAILBOX_EVIDENCE_REQUIRED");
  assert.equal(ago(new Date(Date.now() - 3 * 3600 * 1000).toISOString()), "3 hours ago");
});

test("verifier helpers", async () => {
  const { modesFor, stagesFor, statusMeta, subStatus, stepLabel } = await import("./verdict.js");
  assert.equal(statusMeta("valid").tone, "green");
  assert.equal(statusMeta("accept_all").label, "Accept-all");
  assert.equal(subStatus("catch_all_low_confidence"), "Accept-all domain, low confidence");
  assert.equal(statusMeta("brand_new").label, "brand new");
  assert.equal(subStatus("greylisted"), "Greylisted or rate-limited (retry later)");
  assert.equal(stepLabel("catch_all_control"), "Catch-all test");
  assert.deepEqual(modesFor({ email: 1 }).modes, ["verify"]);
  assert.deepEqual(modesFor({ full_name: 0, website: 2 }).modes, ["find"]);
  assert.deepEqual(modesFor({ full_name: 0, email: 1 }).modes, ["verify", "find", "find_missing"]);
  assert.equal(modesFor({ full_name: 0, company: 1 }).nameOnlyCompany, true);
  const stages = stagesFor({ status: "running", stage: "processing" });
  assert.deepEqual(stages.map(s => s.state), ["done", "active", "todo", "todo"]);
  assert.deepEqual(stagesFor({ status: "completed" }).map(s => s.state), ["done", "done", "done", "done"]);
});
