# How competitors are built, seen as a new user

Screenshots: `local-data/research/teardown/` (private: they show account details). Started
25 Dec 2026. Each step: what the user sees, then what Oikko should take from it.

## Hunter (hunter.io)

1. **Sign-up:** one field first (work email) plus "Sign up with Google". The terms line sits under
   the button ("By signing up, you agree..."), with no checkbox.
2. **Second step:** first name, last name and password, with a password-strength bar.
3. **Confirm email:** a page names the sender (contact@hunter.io), the subject line, and says the
   link lasts 24 hours, with "Resend". This cuts support questions.
4. **LinkedIn gate:** the free plan only starts after "Sign in with LinkedIn" proves a real
   person. The page says what Hunter reads and that it never posts. No API key before this
   step. (`hunter-03-linkedin-validation.jpg`)

Take: the one-field start and the precise "check your inbox" page. Weigh a real-person gate
against abuse of free credits; ours is invite-only today.

## Anymail Finder (app.anymailfinder.com)

1. **API page:** the key is masked, with Reveal, Copy and Rotate, and a warning that anyone with it
   can spend credits. Next to it is a playground: pick an endpoint, fill fields, see the cURL,
   Node, Python or PHP code, press "Send request". A log of API calls sits below.
   (`anymailfinder-01-api-page.jpg`)
2. **Pricing line under the button:** "Pay 1 credit if a valid email is found, otherwise free;
   repeat requests are free for 30 days." This is the same model as Oikko's, stated where the
   user acts.
3. **Banner:** "Start free trial: 100 credits to use right away" across the top of every page.
4. **Since 5 Oct 2026** they no longer return risky addresses: a search returns valid or nothing.

Take: put the API playground and the request log on our API page; repeat the credit rule next to
every action that spends credits.

## Apollo (apollo.io)

1. **Sign-up:** a single email field over a blurred screenshot of the real app (email analytics
   and an AI assistant panel), so the product sells itself before the account exists. Google and
   Microsoft sign-up beside it. "Free forever" in the title. (`apollo-02-signup-modal.jpg`)
2. **Login page:** six ways in (Google, Microsoft, Apple, Claude, organization SSO, email). A
   product picture and "1,000,000+ use our extension" on the right. (`apollo-01-login.jpg`)
3. **After submit:** "You're in. Verify your email to get started", a rating line, and "How did
   you hear about Apollo?" as one click while the user waits for the email.
   (`apollo-03-verify-email.jpg`)
4. **Data:** every match carries `email_status` and `email_domain_catchall`, and Apollo calls
   catch-all addresses "verified". See [Apollo vs Oikko](apollo-vs-oikko-2026-12-25.md).

Take: sign-up over a blurred real screen; ask the attribution question during the wait;
show a catch-all flag per address, as Apollo does, but keep our honest status.

## Still to see

- Apollo after email verification: onboarding questions, first search, credit display.
- Instantly: API keys page (Settings, Integrations, API Keys, with scopes chosen per key and a
  warning that scopes cannot change later); lead finder and verification credits.
