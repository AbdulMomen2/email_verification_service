# Closing the gap with Apollo: research (Stage 1)

25 Dec 2026. Question: Apollo labelled 94 of our 101 leads verified and we labelled 54. How do
the leaders get the other 40, and which of their methods can we use? 25 searches turned up more
than 300 links; the sources that shaped the conclusions are listed at the end. Most are vendor
pages: treat their numbers as claims, not findings. No independent, peer-reviewed benchmark of
catch-all resolution exists.

## What the research says

1. **Apollo's "verified" comes mostly from stored knowledge, not from mail-server checks.** Its help
   centre names a network of over 2 million contributors who connect their mailboxes, email
   engagement tools, third-party providers and public crawling. A reviewer notes that the label
   reflects the last check, not the current state. Independent reviews put Apollo's real accuracy
   at 65-80% against its claimed 91%.
2. **Nobody proves a catch-all address with a mail server alone.** Clearout, Bouncer, Hunter and
   Reacher's docs all say so. Vendors that claim to "resolve" catch-alls (Findymail, LeadMagic,
   Icypeas) do not publish how; LeadMagic only says it uses "signals beyond the SMTP handshake".
3. **Catch-all addresses bounce much more.** Hunter's own test: 27% bounces for accept-all
   addresses against 1% for valid ones (100 vs 100, vendor-run). Hunter advises treating a score
   of 85 or more as valid.
4. **The market labels catch-alls as valid anyway.** Clay's waterfall treats catch-all addresses as
   valid by default. Apollo calls them verified. Anymail Finder stopped returning risky addresses
   in October 2026: it returns valid or nothing.
5. **Clay's 2025 catch-all test** ranks Kitt 87%, Findymail 84%, LeadMagic 81%, Enrichley 78% and
   Enrow 75% accurate on catch-all domains, and finds that a second verifier recovers addresses
   that one misses.
6. **Company size predicts the pattern.** Vendor tables (unsourced) put first@ at about 71% of
   companies with 1-10 people, flast@ ahead at 51-500, and first.last ahead above 1,000. Our leads
   are 5-25 people, so first@ should be our first guess there. Our finder already uses size priors.
7. **One known address settles a company's pattern** (patents RE43118 and US20170061552; Instantly's
   own guide: confirm two or three executive addresses, then apply the pattern). A
   Dirichlet-multinomial over patterns, with a size-based prior, is the sound way to combine one
   or two sightings with the prior.
8. **Free archives hold a company's old pages.** The Wayback Machine CDX API (free, no key) lists every
   archived page of a domain; Common Crawl's index does the same. Archived contact, team and about
   pages often show addresses that the live site has removed.
9. **Microsoft 365 catch-all setups often accept at SMTP and bounce hours later.** A catch-all on
   Google Workspace sends misdirected mail to one mailbox. So for both providers, only delivery
   results tell the truth.
10. **Methods we will not use:** testing addresses through Microsoft or Google sign-in or recovery
    systems (what "bypassing Microsoft catch-alls" usually means), sending test emails from the
    verifier, reading people's inboxes without their clear consent, and scraping search engines
    against their terms.

## Ranked techniques for our 36 guesses and 11 misses

| # | Technique | Helps | Expected gain | Cost | Needs |
| --- | --- | --- | --- | --- | --- |
| 1 | Delivery feedback: Instantly delivered, replied and bounced results per address and per company pattern | guesses | High where the user has campaigned; this is Apollo's real edge, built on our own customers' consented data | low | Instantly key |
| 2 | Calibrated "valid (catch-all)" tier: score each guess from its evidence; label it valid only above a threshold whose bounce rate is measured | guesses | Up to 36, as far as the measured bounce rate allows | low | 1 |
| 3 | Deeper company crawl: more pages (team, about, contact, news, careers), PDFs, and the Wayback archive of those pages | guesses, misses | Medium: a single named address sets the pattern for everyone at the company | medium | none |
| 4 | Pattern model: Dirichlet-multinomial per company, priors by company size, first@ favoured for 1-10 people | guesses | Medium: Apollo agreed with 12 of our 36 guesses; better priors raise that | low | none |
| 5 | Shared learning across customers (patterns only) | all | Grows with use | low | none |
| 6 | More candidates where the server answers clearly (up to 8), and a later retry for slow or "try later" servers | misses | Up to 9 (5 all-rejected, 4 unknown) | low | none |
| 7 | Better company domain matching | misses | Up to 2 | low | none |
| 8 | Public code commits | few | Low for small service firms | low | none |

**Honest target:** techniques 3 to 7 can lift us from 54 to roughly 70-80 proven or measured
answers. Passing Apollo's 94 needs technique 1 and the calibrated tier (2): delivery data is the
only fair way to call a catch-all address valid, and it is exactly what Apollo has and we do not.

## Sources

**Competitors and vendors**
- Apollo: [How Apollo verifies emails](https://knowledge.apollo.io/hc/en-us/articles/10826699994381), [Data overview](https://knowledge.apollo.io/hc/en-us/articles/19331318468621), [Email status overview](https://knowledge.apollo.io/hc/en-us/articles/4423314404621), [Contributor network](https://knowledge.apollo.io/hc/en-us/articles/20727684184589), [How platforms collect data](https://www.apollo.io/insights/how-do-sales-intelligence-platforms-collect-and-verify-contact-data), [Processing notice](https://www.apollo.io/privacy-policy/processing-notice)
- Reviews of Apollo: [Prospeo on Apollo accuracy](https://prospeo.io/s/apollo-io-accuracy), [Instantly on Apollo enrichment](https://instantly.ai/blog/apollo-data-enrichment-review-features-pricing/), [Bardeen](https://bardeen.ai/answers/how-does-apollo-io-get-emails), [Octoparse](https://www.octoparse.com/blog/apollo-email-finder)
- Hunter: [Accept-all guide and 27% test](https://hunter.io/blog/ultimate-guide-accept-all-catch-all/), [Accept-all help](https://help.hunter.io/en/articles/1935079-what-is-an-accept-all-email-address), [Confidence score](https://help.hunter.io/using-hunter/email-verifier-and-confidence-score), [Best practices](https://hunter.io/email-verification-guide/email-verification-best-practices), [API docs](https://hunter.io/api-documentation/v2)
- Anymail Finder: [Benchmark](https://anymailfinder.com/blog/email-verifier-benchmark), [Catch-all handling](https://help.anymailfinder.com/en/article/how-does-anymail-finder-handle-catch-all-emails-1nsozhp/), [Catch-all article](https://anymailfinder.com/blog/what-is-a-catch-all-email-and-how-to-verify-it), [Find person API](https://anymailfinder.com/email-finder-api/docs/find-person-email)
- Findymail: [Verifier](https://www.findymail.com/email-verifier/), [Catch-all emails](https://findymail.com/blog/what-are-catch-all-emails), [Verify without sending](https://findymail.com/blog/verify-email-addresses-without-sending-email)
- LeadMagic: [Catch-all glossary](https://leadmagic.io/glossary/catch-all-email), [Catch-all guide](https://leadmagic.io/blog/catch-all-domains-guide), [Enterprise gateways](https://leadmagic.io/blog/enterprise-catch-all-security-gateways), [Catch-all vs risky vs unknown](https://leadmagic.io/blog/email-verifier-catch-all-risky-unknown-exposed), [Validation waterfall](https://leadmagic.io/blog/email-validation-waterfall-guide), [Clay catch-all validation](https://leadmagic.io/blog/clay-waterfall-catch-all-validation)
- Icypeas: [Apollo partner page](https://www.apollo.io/product/integrations/partner/icypeas), [Clay community thread](https://community.clay.com/x/content-and-events/msg_XxKF1TzXmFD5/evaluating-email-verifiers-for-finding-untapped-en)
- Clearout: [Catch-all resolver](https://clearout.io/catch-all-email-verification/), [Unresolved catch-alls](https://clearout.io/blog/unresolved-catch-all-emails/), [Catch-alls in cold outreach](https://clearout.io/blog/catch-all-emails-in-cold-outreach/)
- ZeroBounce: [Catch-all domains](https://www.zerobounce.net/docs/frequently-asked-questions/questions-about-our-services/what-are-catch-all-domains), [Domain search API](https://www.zerobounce.net/docs/domain-search-api), [Catch-all improvements](https://www.aap.com.au/aapreleases/cision20260708ae99748/)
- Others: [Mailgun on catch-alls](https://www.mailgun.com/blog/product/catch-all-email-verifications/), [Snov.io](https://snov.io/blog/how-to-verify-catch-all-emails/), [Bouncer](https://www.usebouncer.com/?p=961814), [Dropcontact listing](https://workspace.google.com/marketplace/app/dropcontact/557472153363), [Dropcontact Clay test](https://www.dropcontact.com/clay-email-waterfall), [BounceZero](https://bouncezero.io/blog/catch-all-domains-cold-email-strategy), [GetProspect](https://getprospect.com/email-verifier/catch-all-emails), [Mailgenius](https://www.mailgenius.com/catch-all-email/), [La Growth Machine](https://lagrowthmachine.com/email-catch-all/), [QuickEmailVerification on delayed bounces](https://quickemailverification.com/learn/delayed-bounces), [SMTPedia catch-all reference](https://smtpedia.com/catch-all-detection/)

**Benchmarks and studies**
- [Clay catch-all verifiers 2025](https://www.clay.com/data-tests/best-catchall-email-verifiers-2025), [Clay verification methodology](https://www.clay.com/blog/work-email-verification-methodology), [Clay work-email data test](https://university.clay.com/docs/data-test-work-email-providers), [Clay work-email waterfall](https://university.clay.com/docs/work-email-waterfall), [Clay verification guide](https://www.clay.com/guides/how-to-verify-email-addresses), [Clay work emails by segment](https://www.clay.com/blog/work-emails-by-segment)
- [Instantly verification data study](https://instantly.ai/blog/email-verification-data-study/), [Instantly 2026 benchmark](https://instantly.ai/blog/2026-email-verification-benchmark-accuracy-scores-for-8-top-tools/), [Instantly finder accuracy and bounce risk](https://instantly.ai/blog/email-finder-accuracy-bounce-risk/), [Instantly catch-all verification help](https://help.instantly.ai/en/articles/9662611-catch-all-email-verification)
- [Hunter best verifiers](https://hunter.io/email-verification-guide/best-email-verifiers), [ZeroBounce benchmark](https://www.zerobounce.net/benchmark), [FullEnrich comparison](https://fullenrich.com/email-verifier-comparison), [Prospeo catch-all verification](https://prospeo.io/s/catch-all-email-verification), [Prospeo ZeroBounce catch-all](https://prospeo.io/s/zerobounce-catch-all), [Prospeo email verifier data](https://prospeo.io/s/e-mail-verifier)
- Practitioner write-ups: [DEV: what Apollo and Hunter don't tell you](https://dev.to/zackrag/catch-all-email-verification-in-b2b-prospecting-what-apollo-and-hunterio-dont-tell-you-59o7), [DEV: status codes decoded](https://dev.to/zackrag/email-verification-status-codes-decoded-what-risky-unknown-and-accept-all-actually-mean-across-10dc), [DEV: detecting catch-alls](https://dev.to/jamessib/how-to-detect-catch-all-email-domains-in-node-and-python-4218), [DEV: no clean way to verify](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn), [LeadMagic on SMTP mechanics](https://leadmagic.io/blog/smtp-email-verification-mechanics), [Suped on Gmail false positives](https://www.suped.com/learn/email-deliverability/can-gmail-give-false-positive-smtp-bounce-responses), [Clay community on catch-alls](https://community.clay.com/x/support/28zsou7bb9b1/best-solution-for-verifying-catch-all-emails-in-cl), [Tomba on cold email Reddit](https://tomba.io/blog/cold-email-reddit)

**Patterns and patents**
- [US20170061552A1](https://patents.google.com/patent/US20170061552A1/en), [RE43118](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/RE43118), [US 7149780](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7149780), [US 8495151](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/8495151), [US 8751459](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/8751459)
- [Instantly: domain pattern analysis](https://instantly.ai/blog/domain-pattern-analysis-executive-emails/), [Boolean Strings: corporate email formats](https://booleanstrings.com/2014/01/11/researching-corporate-email-formats/), [Prospeo: permutation by company size](https://prospeo.io/s/email-permutation), [Prospeo: guess the format](https://prospeo.io/s/guess-email-address-format), [Tomba: formats](https://tomba.io/blog/example-of-business-email-address), [Tomba: pattern](https://tomba.io/blog/email-address-pattern), [Emailchaser format finder](https://www.emailchaser.com/company-email-format-finder), [RocketReach format](https://rocketreach.co/email-email-format_b4b90a63fb2c8dfe), [Apify pattern finder](https://apify.com/dev00/email-pattern-finder)

**Research on names and usernames**
- [Hämäläinen, Names journal](https://ans-names.pitt.edu/ans/article/download/2364/2334/5380), [University of Hertfordshire usernames study](https://uhra.herts.ac.uk/id/eprint/8353/1/3_KER_editing_revisedSK_NL_without_markup.pdf)

**Open-source tools**
- [Reacher (check-if-email-exists)](https://github.com/reacherhq/check-if-email-exists), [theHarvester](https://github.com/opsdisk/theHarvester), [theHarvester on Kali](https://www.kali.org/tools/theharvester), [SimplyEmail](https://github.com/trustedsec/SimplyEmail), [EmailHarvester](https://pypi.org/project/EmailHarvester), [git2mail](https://docs.rs/crate/git2mail/0.3.5), [CSO: open-source intelligence tools](https://www.csoonline.com/article/567859)

**Free data sources**
- [Wayback CDX server README](https://raw.githubusercontent.com/internetarchive/wayback/master/wayback-cdx-server/README.md), [pywb CDX API](https://github.com/webrecorder/pywb/wiki/CDX-Server-API), [Common Crawl CDXJ index](https://commoncrawl.org/cdxj-index), [Common Crawl index server](https://index.commoncrawl.org/), [Common Crawl URL index](https://blog.commoncrawl.org/url-index), [Common Crawl on listing domains](https://groups.google.com/g/common-crawl/c/nXCxaJBnbvU), [GitHub commit search](https://docs.github.com/en/search-github/searching-on-github/searching-commits)

**Providers, deliverability and law**
- [Microsoft DBEB](https://learn.microsoft.com/exchange/mail-flow-best-practices/use-directory-based-edge-blocking), [Microsoft 550 5.4.1](https://support.microsoft.com/en-us/servicing/exchange/non-delivery-report/ndr-error-code-550-5-4-1-recipient-address-rejected-access-denied), [Google catch-all routing](https://support.google.com/a/answer/12109979), [Google: some recipients don't get my email](https://knowledge.workspace.google.com/admin/support/troubleshooting/some-recipients-dont-get-my-email), [Gmail SMTP errors](https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes), [Suped: provider limits](https://www.suped.com/learn/email-deliverability/what-are-common-connection-and-message-limits-imposed-by-different-email-providers)
- [Instantly list-leads API](https://developer.instantly.ai/api-reference/lead/list-leads.md), [EDPB legitimate interest guidelines](https://www.edpb.europa.eu/system/files/2026-11/edpb_guidelines_202401_legitimateinterest_v2_en.pdf), [Dropcontact on GDPR and prospecting](https://support.dropcontact.com/article/240-does-the-gdpr-still-allow-me-to-send-prospecting-emails), [Cognism on legitimate interest](https://cognism.com/blog/legitimate-interest-gdpr-b2b-marketers-guide)
