# When a domain or our server's IP lands on a blocklist

## What happened on 25 Dec 2026

- A company mail server refused our checks because "sender domain is blocklisted"
  (Spamhaus).
- Spamhaus's domain list (DBL) then showed probe.oikkoaigrowth.com (our HELO name),
  check.oikkoaigrowth.com (our MAIL FROM), and later oikkoaigrowth.com itself, as spam
  domains (code 127.0.1.2). The listing spread over a few hours; Spamhaus's servers disagreed
  while it spread.
- oikkoai.com (the product) and the server's IP address stayed clean.
- Likely cause: hundreds of address checks from a new server, many of them to addresses that
  do not exist (test addresses and wrong guesses). To a mail server that looks like someone
  harvesting addresses. Cold campaigns from the same domain may have added to it. The reason
  on Spamhaus's result page settles which.

## Rules that prevent it

1. **Separate domains for separate jobs.** One domain (or more) only for checks; others for
   campaigns; oikkoai.com for the product and nothing else. A listing then hits one job only.
2. **Keep a spare check domain ready:** registered, with DNS, SPF and reverse DNS set up.
   Switching means changing `OIKKO_PROBE_HELO` and `OIKKO_PROBE_MAIL_FROM` in
   /etc/oikko/oikko.env.
3. **Few checks per company,** stop at the first "too many invalid recipients", and ask a second
   opinion instead of trying many guesses with the server.
4. **Reverse DNS for the server IP** that matches the HELO name.

## Detection (automatic)

- The service checks the HELO and MAIL FROM domains on Spamhaus DBL every 15 minutes, and
  the IP on Spamhaus ZEN, Barracuda and SpamCop. It asks every responsive Spamhaus server and
  treats one listing as listed.
- A listing pauses mail-server checks by itself. Finds and verifications go on without
  mail-server proof (or with the second opinion, if it is switched on).
- Proof runs stop at once on a listing.

## Response, step by step

1. **Stop.** Checks pause on their own. To be sure, set `OIKKO_PROBE_PAUSED=1` in
   /etc/oikko/oikko.env (back up the file with `cp -p` first; keep it root:oikko 640).
2. **Look up every name** at https://check.spamhaus.org: the domain, its HELO and MAIL FROM
   names, and the server IP. Note the list, the reason and the date.
3. **Protect the campaigns.** If a campaign domain is listed, pause the campaigns that send
   from it, or move them to another warmed domain, until it is clear.
4. **Fix the cause** that the reason names (for checks: fewer checks, a separate domain).
5. **Request removal** on Spamhaus's result page. The domain owner does this. Removal is
   usually quick when the cause is fixed. Repeated listings take longer.
6. **Resume slowly:** with the spare check domain, or with the old one once it is clear. Start
   with few workers and watch the health checks.
7. **Write it down:** what happened, when, and what changed, in this file.
