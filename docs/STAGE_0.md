# Stage 0 verification feasibility

The supplied logistics CSV has 114,661 populated business email rows and
111,568 distinct trimmed values. It can exercise bulk parsing later. It has no
mailbox outcome labels and is excluded from this scorecard.

## Sample to assemble

Aim for about 200 labeled cases across Google, Microsoft, Yahoo, Zoho,
custom mail servers, and security gateways where controlled fixtures are
available. Record absent provider classes as coverage gaps. Use accounts
you control for current known-good and known-bad labels. Keep historical
delivery and confirmed recipient-not-found outcomes in a separate cohort.
A policy bounce or mailbox-full event is insufficient to label a mailbox bad.

Keep the address-to-case mapping under local-data/. The scorecard takes
opaque case IDs, provider class, cohort, truth, route, observed result,
latency, and cost. Compare routes on the same case IDs. Review label coverage
and disagreements before choosing a route for each provider class. Record
UNKNOWN when evidence does not support a route. Historical rates describe
the retrospective cohort and may differ from current controlled results.

## Run the synthetic scorecard

```sh
uv run --locked oikko-email feasibility-scorecard tests/fixtures/stage0-observations.csv
```

The fixture demonstrates a false accept on one route, a 50% unknown rate on
another, and a separately reported historical catch-all. The numbers are
synthetic. No network or address data is needed to run the scorecard.

## Acceptance status

0A has a working scorecard. It still needs the labeled sample and confirmed
provider coverage. 0B needs observations from the approved verification route
or routes, plus evidence of egress readiness if testing an in-house host.
No real provider conclusions or host selections have been recorded.

## Operator handoff

- Name the sending platform. Export recipient-level delivery and bounce
  events with recipient, event time, message ID, and diagnostic code.
  If historical events are unavailable, provide known-good and known-bad
  cases on domains you control. Keep the labels and provenance with the cases.
- Choose a verification route for the controlled trial. For an API, configure
  its dedicated credential in a local environment or secret manager, confirm
  the processing terms and region, and set a trial credit cap. For in-house
  SMTP, identify the approved test host and its network owner.
- Export email and domain suppressions from the sending platform or CRM as
  scope,value CSV and place it under local-data/. Confirm launch market and
  the first campaign's handling of free, role, catch-all, and unknown addresses.

## Open-source path for a first campaign

No sending history is available. Start with a loopback SMTP fixture built with Python's standard library and a
controlled DNS fixture to exercise the Python verifier, decision rules, and
reports. This requires no paid API, public SMTP host, or real recipient list.
Record synthetic observations under a distinct route name and keep them
out of measurements of real provider accuracy.

For the next gate, check whether Oikko already controls an email domain.
Confirm that you or a teammate can manage its mailboxes or aliases. Start
with a few intentionally configured existing and nonexistent test recipients.
Expand across providers only where you have authorized, controlled targets.
The original prospect CSV remains unlabeled.

If there is no CRM or sending platform, start the suppression register under
local-data/ with the CSV header `scope,value`. Add internal email or domain
blocks and any opt-outs already received. A header-only register means no
entries have been recorded.

Before live self-hosted evaluation, confirm the host operator permits the
test and provides suitable SMTP egress for the authorized sample. An
optional free-tier API can be used as a comparator on controlled cases.
It is not a dependency of the open-source workflow.

### Run the loopback lab

```sh
uv run --locked oikko-email verify-lab
```

Pass `--observations local-data/stage0-loopback-observations.csv` to write a
scorecard input file. Choose a new filename if it already exists.
The lab uses an ephemeral loopback port, built-in synthetic addresses, and
injected routing evidence. It exercises recipient responses, catch-all,
greylisting, quota failures, ambiguous rejections, and policy refusal.
It does not issue DATA or run real DNS queries. The synthetic results
cannot establish public provider accuracy. A live comparison still needs
a controlled inventory and approved test infrastructure.
