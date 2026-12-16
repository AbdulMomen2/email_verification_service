---
name: oikko-email-verification
description: Plan, implement, or review Oikko AI's email verifier and email finder (SMTP probing, catch-all handling, pattern learning, list jobs, MCP), and the optional campaign add-on.
---

# Oikko email verification

Read the repository's AGENTS.md and docs/ARCHITECTURE.md. Determine the active phase in docs/BUILD_PLAN.md and its acceptance evidence before expanding the implementation.

- Keep the verifier and finder independent. The finder calls the verifier through its interface; neither imports campaigns. Blocked, throttled or ambiguous probes are UNKNOWN, never invalid. Catch-all is never upgraded to valid without proof. Never send DATA, rotate IPs, or use provider login or enumeration tricks.

- Keep mailbox evidence and campaign eligibility independent. Apply hard rejections and profile gates before the campaign score. Use stable, versioned reason codes and preserve explicit unknowns.
- Prefer focused tests for evidence boundaries. Include ambiguous SMTP responses, temporary DNS failures, catch-all, SMTPUTF8, suppression precedence, and unsafe spreadsheet cells when relevant. Use synthetic fixtures and controlled local servers by default.
- For reusable verification, retain the evidence and its collection time. Reapply current suppression and campaign policy when deciding whether an address belongs in a new list.
- Compare verifier coverage and false positives by provider on a controlled sample before choosing a live adapter. Start live evaluation only with an authorized host, tool, and dataset. Keep recipient outcome imports separate from mailbox inference.
