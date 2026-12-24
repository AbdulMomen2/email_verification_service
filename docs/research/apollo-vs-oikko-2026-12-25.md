# Oikko vs Apollo on the same 101 leads (25 Dec 2026)

The same 101 leads (owners and CEOs of US facilities companies, 5 to 25 people) went through
Oikko's finder (live, from the OVH server) and Apollo's standard people match (98 credits).
Answer files: `local-data/proof/board/ours.jsonl` and `apollo.jsonl`. Report:
`oikko-email scoreboard report local-data/proof/people.csv --answers ours=... apollo=...`.

## Result

| | Oikko | Apollo |
| --- | --- | --- |
| Address given | 94 | 94 |
| Called valid | 54 | 94 |
| Best guess (risky) | 36 | 0 |
| Unknown | 4 | 0 |
| Nothing | 7 | 7 |

- Both called the lead valid: 52. Same address: 45. Different address: 7, all at companies
  whose server rejects unknown users, so both addresses were accepted there (aliases such as
  first@ and first.last@). Neither is proven wrong until mail is sent.
- Our 36 guesses: Apollo gives the same address for 12 and a different one for 22, and has
  nothing for 2.
- Apollo marks 28 of the 36 guessed companies' domains as catch-all too. So these companies
  really accept every address: it is not Google hiding answers from a new sender.
- Of our 11 leads with no usable answer (7 nothing, 4 unknown), Apollo has an address for 8.

## What it means

- Apollo's lead is its database, not its mail-server checks: it calls catch-all addresses
  "verified" because it has seen them before. Our checks cannot prove an address on a catch-all
  server; only real sends can.
- Who is right on the 22 different guesses and the 7 different valid addresses is unknown until
  Instantly's bounce data is read (`oikko-email scoreboard truth`).
- Apollo labels everything "verified", including catch-all addresses. If some bounce, our honest
  "risky" label is a selling point; if none bounce, we lose on coverage.

## Next

1. Read Instantly bounces for these leads and score both tools on real outcomes.
2. Learn the pattern of each catch-all company from any proven address (Apollo's 12 agreements
   suggest the pattern guess is often right; the 22 differences show where it is not).
3. Raise the per-company check limit where the server answers clearly, for the 5 leads whose
   five candidates were all rejected.
