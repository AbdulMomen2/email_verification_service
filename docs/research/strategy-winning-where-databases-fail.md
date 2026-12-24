# Winning where the big databases are weak

25 Dec 2026. On LinkedIn-listed US companies, Apollo's stored data beats our live checks on
coverage (94 against 54 labelled valid on our 101 leads). We will not out-store Apollo soon.
We can win where stored data is thin or stale, and on the promise a buyer cares about: mail
that does not bounce. Each wedge below names who pays, why the database tools fail them,
and the test that proves we win.

## Who pays

Cold-email agencies and founders who send from their own domains and lose them to bounces;
people who prospect small and local businesses; teams selling into markets outside the US
and Western Europe. Reviews say this in their own words: Apollo's accuracy "varies,
especially for smaller companies or non-US markets" (G2, Capterra), and "Outdated data" is one
of its most common complaints (412 G2 reviews).

## The wedges

1. **Businesses that databases do not list.** Trades, cleaning, clinics, local services:
   companies found on maps and directories rather than LinkedIn. A database needs a
   contributor to have emailed them; we need only their website and their mail server.
   *Test:* 100 local businesses from a map directory, owner names from their websites, us
   against Apollo.
2. **Names databases mangle.** South Asia, the Middle East, Latin America: family name first,
   Arabic spellings, "Muhammad" prefixes, particles. Our name parser handles these (13 groups
   in the finder benchmark, 50 of 52 found). *Test:* 100 leads from Bangladesh, the Gulf and
   India, us against Apollo.
3. **Pay only for mail that arrives.** We charge only for valid addresses. Go further:
   connect the user's sender (Instantly first), and give back the credit for every valid
   address that hard-bounces, automatically, per address. Findymail's guarantee is a 5%
   campaign-level threshold claimed through support; ours would be per address and
   automatic. A buyer can trust it because we can afford it: our valid answers are proven.
4. **Proof with every answer.** The server's reply, every source with its date (for example an
   archived team page from 2021), the pattern and where it came from, and the catch-all flag.
   Agencies can show it to clients; data-protection requests get a real source. No
   competitor shows this.
5. **A safe way to send to catch-all companies.** Instead of calling them verified, release
   catch-all addresses in small waves, best score first, pause at a bounce threshold, and
   learn each company's pattern from the first deliveries. With consent, only the learned
   pattern is shared across customers: our own outcome network, built without reading
   anyone's inbox. This turns the 36 "guesses" into proven answers, company by company, and
   it is exactly what the campaign add-on is for.
6. **Fresh at the moment of sending.** Apollo's "verified" is the last check it ran. We re-check
   in the sender (API, MCP or Instantly) just before a campaign starts; an address that
   changed since last month never goes out.
7. **Built for AI agents and for small budgets.** Finder and verifier as MCP tools, 1 credit per
   valid address, nothing for risky or unknown.

## Order of work

1. Keep the evidence fast: the archive lookup gets a time limit and never blocks a find; when
   it is slow its result is stored for the next lookup.
2. Wedge tests 1 and 2: 100 leads each, us against Apollo (up to 82 Apollo credits are left this
   month). These decide where we lead in marketing.
3. The sender connection (Instantly): read results, give credits back for bounces, feed
   deliveries into the company pattern (wedges 3 and 5).
4. The safe-send waves for catch-all addresses in the campaign add-on (wedge 5).
5. Proof view in the app and export (wedge 4).

## What we need

- An Instantly key from the workspace that sends the campaigns (the key given is from an
  empty workspace made on 24 Dec).
- A yes for the Apollo credits in each wedge test, and lead lists for wedges 1 and 2 (or a yes to
  build them from public directories).

Sources: [G2 reviews of Apollo](https://www.g2.com/products/Apollo-io/reviews),
[Capterra reviews](https://www.capterra.com/p/158696/Apollo/reviews/),
[ZoomInfo on Apollo reviews](https://pipeline.zoominfo.com/sales/apollo-reviews),
[Findymail pricing and guarantee](https://www.findymail.com/pricing),
[LeadMagic on the guarantee's fine print](https://leadmagic.io/blog/findymail-bounce-guarantee-fine-print),
[NeverBounce guarantee](https://neverbounce.com/help/getting-started/our-guarantee), and the
research in [closing-the-apollo-gap.md](closing-the-apollo-gap.md).
