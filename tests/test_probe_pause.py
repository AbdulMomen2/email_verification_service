"""Mail servers are not asked while the operator pauses probing or our domain is listed."""

from oikko_email.pipeline import services as module
from oikko_email.pipeline.services import Services
from oikko_email.verification.smtp_probe import ProbeIdentity

IDENTITY = ProbeIdentity("probe.example.org", "verify@check.example.org")


def test_the_operator_switch_stops_probing(monkeypatch):
    monkeypatch.setenv("OIKKO_PROBE_PAUSED", "1")
    services = Services(identity=IDENTITY, web=False)
    assert services._prober() is None
    assert "OIKKO_PROBE_PAUSED" in services.probing_paused()


def test_a_listed_sender_domain_stops_probing_and_is_rechecked_later(monkeypatch):
    monkeypatch.delenv("OIKKO_PROBE_PAUSED", raising=False)
    answers = iter(["probe.example.org is listed on Spamhaus DBL: 127.0.1.2", None])
    monkeypatch.setattr(
        "oikko_email.verification.identity.sender_domain_listing", lambda identity: next(answers)
    )
    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    services = Services(identity=IDENTITY, web=False)
    assert services._prober() is None
    now[0] += 100
    assert services._prober() is None  # the answer is kept for 15 minutes
    now[0] += module.LISTED_RECHECK_S
    assert services._prober() is not None


def test_a_failed_listing_lookup_does_not_stop_the_service(monkeypatch):
    monkeypatch.delenv("OIKKO_PROBE_PAUSED", raising=False)

    def broken(identity):
        raise RuntimeError("dns down")

    monkeypatch.setattr("oikko_email.verification.identity.sender_domain_listing", broken)
    assert Services(identity=IDENTITY, web=False)._prober() is not None
