from oikko_email.verification.engine import MemoryCache, Verifier, result_from_dict
from oikko_email.verification.smtp_fixture import fixture_lookup, fixture_verifier, running_fixture
from oikko_email.verification.verdict import CatchAllEvidence, Status

EMAILS = {
    "known@fixture.example.org": ("valid", "smtp_accepted"),
    "missing@fixture.example.org": ("invalid", "mailbox_not_found"),
    "greylist@fixture.example.org": ("unknown", "greylisted"),
    "blocked@fixture.example.org": ("unknown", "blocked"),
    "full@fixture.example.org": ("risky", "mailbox_full"),
    "info@fixture.example.org": ("invalid", "mailbox_not_found"),
    "anyone@catchall.example.org": ("risky", "catch_all_low_confidence"),
    "ghost@m365.example.org": ("invalid", "mailbox_not_found"),
    "x@busy.example.org": ("unknown", "blocked"),
    "a@nomx.example.org": ("invalid", "no_mail_host"),
    "a@dnsfail.example.org": ("unknown", "timeout"),
    "a@nowhere.example.org": ("invalid", "no_mail_host"),
    "not an email": ("invalid", "bad_syntax"),
    "someone@gamil.com": ("risky", "possible_typo"),
    '"quoted local"@fixture.example.org': ("invalid", "bad_syntax"),
}


def test_bulk_verification_yields_every_status():
    with running_fixture() as server:
        verifier = fixture_verifier(server)
        results = verifier.verify_many(list(EMAILS))
        assert server.data_attempts == 0
    got = {result.email: (result.status.value, result.sub_status) for result in results}
    assert got == EMAILS
    by_email = {result.email: result for result in results}
    known = by_email["known@fixture.example.org"]
    assert [step.name for step in known.steps] == [
        "syntax",
        "domain_signals",
        "dns",
        "provider",
        "smtp_connect",
        "catch_all_control",
        "rcpt",
        "verdict",
    ]
    assert known.smtp_code == 250 and known.is_catch_all is False and known.confidence == 95
    assert known.final and known.billable and "random_address_rejected" in known.reasons
    assert known.reasons[0] == "smtp_250" and known.provider_class == "self_hosted"
    greylisted = by_email["greylist@fixture.example.org"]
    assert greylisted.retry_after_seconds == 600 and not greylisted.final
    assert not greylisted.billable  # R10: unknown is never billed
    assert by_email["x@busy.example.org"].status == Status.UNKNOWN
    assert by_email["missing@fixture.example.org"].enhanced_code == "5.1.1"


def test_one_session_per_domain_and_cache_reuse():
    cache = MemoryCache()
    with running_fixture() as server:
        verifier = fixture_verifier(server, cache=cache)
        first = verifier.verify_many(["known@fixture.example.org", "missing@fixture.example.org"])
        sessions = server.sessions
        again = fixture_verifier(server, cache=cache).verify_one("known@fixture.example.org")
        assert server.sessions == sessions == 1
    assert not first[0].from_cache and again.from_cache and not again.billable
    assert again.status == Status.VALID
    assert result_from_dict(first[0].to_dict()) == first[0]


def test_catch_all_is_cached_per_domain_and_confidence_uses_evidence():
    cache = MemoryCache()
    with running_fixture() as server:
        verifier = fixture_verifier(
            server,
            cache=cache,
            catch_all_evidence=lambda address: CatchAllEvidence(
                pattern=0.9, evidence=1.0 if address.startswith("ceo") else 0.0
            ),
        )
        plain, published = verifier.verify_many(
            ["guess@catchall.example.org", "ceo@catchall.example.org"]
        )
        later = verifier.verify_one("other@catchall.example.org")
    facts = cache.get_domain("catchall.example.org")
    assert facts["catch_all"] is True and facts["catch_all_checked_at"]
    assert plain.status == later.status == Status.RISKY  # score 36: low confidence
    assert published.status == Status.ACCEPT_ALL and published.confidence == 66
    assert published.confidence > plain.confidence
    assert any("cached" in step.detail for step in later.steps)


def test_a_saved_catch_all_answer_follows_new_evidence():
    cache, published = MemoryCache(), set()

    def evidence(address):
        return (
            CatchAllEvidence(pattern=1.0, evidence=0.8)
            if address in published
            else CatchAllEvidence()
        )

    with running_fixture() as server:
        first = fixture_verifier(server, cache=cache, catch_all_evidence=evidence).verify_one(
            "sales@catchall.example.org"
        )
        published.add("sales@catchall.example.org")  # the company's page shows it since
        again = fixture_verifier(server, cache=cache, catch_all_evidence=evidence).verify_one(
            "sales@catchall.example.org"
        )
    assert first.status == Status.RISKY and again.from_cache
    assert again.status == Status.ACCEPT_ALL and again.confidence == 64
    assert "evidence_score:0.80" in again.reasons and again.reasons[-1] == "score_is_an_estimate"


def test_bounce_history_marks_catch_all_invalid():
    cache = MemoryCache()
    cache.bounces.add("old@catchall.example.org")
    with running_fixture() as server:
        result = fixture_verifier(server, cache=cache).verify_one("old@catchall.example.org")
    assert (result.status, result.sub_status) == (Status.INVALID, "mailbox_not_found")
    assert "hard_bounce_history" in result.reasons


def test_without_a_prober_every_check_but_smtp_runs():
    result = Verifier(routing=fixture_lookup).verify_one("known@fixture.example.org")
    assert (result.status, result.sub_status) == (Status.UNKNOWN, "cannot_verify")
    assert result.steps[-2].detail == "live probing is off"


def test_consumer_providers_are_not_probed():
    from oikko_email.verification.routing import MailRoute, RoutingEvidence, RoutingStatus

    def lookup(domain):
        return RoutingEvidence(
            RoutingStatus.MX_PRESENT, (MailRoute("mta5.am0.yahoodns.net", 1, ("192.0.2.1",)),)
        )

    with running_fixture() as server:
        verifier = fixture_verifier(server)
        verifier.routing = lookup
        result = verifier.verify_one("someone@yahoo.com")
        assert server.sessions == 0
    # Spec 5.5: Yahoo accepts every RCPT, so the address is accept_all, scored without SMTP.
    assert (result.status, result.sub_status) == (Status.ACCEPT_ALL, "catch_all_medium_confidence")
    assert "provider_anti_enumeration" in result.reasons


def test_domain_facts_for_the_finder():
    with running_fixture() as server:
        verifier = fixture_verifier(server)
        facts = verifier.domain_facts("catchall.example.org")
        plain = verifier.domain_facts("fixture.example.org")
    assert facts.catch_all is True and plain.catch_all is False
    assert facts.provider == "self_hosted" and facts.probe_supported
    assert facts.accepts_mail and not facts.null_mx and facts.catch_all_checked_at


def test_suppressed_addresses_are_do_not_mail_and_never_probed():
    with running_fixture() as server:
        verifier = fixture_verifier(server, suppressed=lambda address: address.startswith("known"))
        result = verifier.verify_one("Known@fixture.example.org")
        assert server.sessions == 0
    assert (result.status, result.sub_status) == (Status.DO_NOT_MAIL, "suppressed")
    assert not result.billable


def test_canary_drift_makes_accepts_unknown():
    with running_fixture() as server:
        verifier = fixture_verifier(server, untrusted_providers=lambda: {"self_hosted"})
        result = verifier.verify_one("known@fixture.example.org")
    assert (result.status, result.sub_status) == (Status.UNKNOWN, "cannot_verify")


def test_history_receives_one_attempt_per_probed_address():
    attempts = []
    with running_fixture() as server:
        fixture_verifier(server, history=attempts.extend).verify_many(
            ["known@fixture.example.org", "missing@fixture.example.org"]
        )
    by_email = {attempt["email"]: attempt for attempt in attempts}
    assert by_email["missing@fixture.example.org"]["enhanced_code"] == "5.1.1"
    assert by_email["known@fixture.example.org"]["smtp_code"] == 250
    assert all(attempt["probe_ip"] and attempt["mx_used"] for attempt in attempts)


def test_presend_max_age_forces_a_fresh_check():
    from datetime import UTC, datetime, timedelta

    cache = MemoryCache()
    with running_fixture() as server:
        old = fixture_verifier(server, cache=cache, now=lambda: datetime.now(UTC) - timedelta(10))
        old.verify_one("known@fixture.example.org")
        fresh = fixture_verifier(server, cache=cache)
        assert fresh.verify_one("known@fixture.example.org").from_cache
        again = fresh.verify_one("known@fixture.example.org", max_age_days=7)
    assert not again.from_cache


def test_a_provider_can_get_fewer_recipients_per_session(monkeypatch):
    # Microsoft 365 answers "452 4.5.3 Too many recipients" to a new sender's busy sessions,
    # so smtp.max_rcpt_by_provider gives it one recipient a session.
    from oikko_email import settings

    real = settings.get
    limits = {"self_hosted": 1}
    monkeypatch.setattr(
        settings,
        "get",
        lambda key, default=None: (
            limits if key == "smtp.max_rcpt_by_provider" else real(key, default)
        ),
    )
    with running_fixture() as server:
        fixture_verifier(server).verify_many(["ghost@m365.example.org", "owner@m365.example.org"])
        assert server.sessions == 2
    assert real("smtp.max_rcpt_by_provider") == {"microsoft365": 1}
