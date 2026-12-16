# Live accuracy runs

Totals only. Names, addresses and server replies stay in `local-data/proof/` (not in git).
Run with `oikko-email prove`; the limits are in `src/oikko_email/proof/guard.py`.

## December 17, 2026, attempt 1: stopped, no accuracy result

101 people at 97 companies, from an office connection without reverse DNS.

| Part | Result |
|---|---|
| Dry run (DNS and websites) | 76 company sites read, 47 publish an address, 9 of the 101 people are published by name. 17 sites refuse our crawler (HTTP 403). |
| Live | 3 companies tried, then a crash. No recipient was ever asked about: 1 was unreachable over IPv6, 2 refused our IP address, citing Spamhaus. |

Defects found only by contacting real servers, all fixed with tests:

1. STARTTLS crashed on every server that offers it. The simulator always declined it.
2. Microsoft 365 lists IPv6 addresses first; without IPv6 we gave up before trying IPv4.
3. A server that stopped answering was recorded as a disconnect, so slow servers were not
   recognised (found by a new simulator case).
4. A refusal at the greeting did not count as a refusal, and one failing server ended the run.

The Spamhaus listing was there before the first check. `probe-health` had reported it as
"unknown", because Spamhaus does not answer public DNS resolvers.
