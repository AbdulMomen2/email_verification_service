# Oikko AI project instructions

- The product is two independent services that can also chain: an email finder (person → email) and an email verifier (email → status). Campaigns are an optional add-on behind `OIKKO_FEATURE_CAMPAIGNS`. The verifier never imports the finder or campaigns; the finder reaches the verifier only through its interface.
- For finder, verifier and campaign work, read [the project skill](skills/oikko-email-verification/SKILL.md) and [the architecture](docs/ARCHITECTURE.md).
- Keep verification facts, sender risk, campaign fit, and the final decision distinct. Use UNKNOWN when evidence is incomplete.
- Run local checks and suppression before remote mailbox verification. Never send messages from the verifier, test credentials, or bypass provider controls.
- Preserve source rows. Keep canonical addresses internal to deduplication. Redact email addresses and secrets in logs.
- Keep campaign rules independent of storage, network clients, and entry points. Introduce interfaces at external boundaries when a caller needs them.
- Apply changes by stage. Run pytest, Ruff lint, and Ruff format checks before handing off changes.
- When a milestone depends on external inputs, tell the operator what is needed, where to obtain it, and how to supply it. Distinguish operator inputs from remaining engineering work. Keep credentials out of chat and source files.
