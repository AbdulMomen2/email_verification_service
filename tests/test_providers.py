from unittest.mock import Mock

import pytest
from dns.exception import Timeout
from dns.resolver import NoNameservers

from oikko_email.verification import routing
from oikko_email.verification.providers import fingerprint, is_free_mail, is_role
from oikko_email.verification.routing import RoutingStatus, error_subtype, lookup_routing


@pytest.mark.parametrize(
    ("domain", "mx", "name", "probe"),
    [
        ("acme.com", ["aspmx.l.google.com."], "google", True),
        ("acme.com", ["alt1.aspmx.l.google.com"], "google", True),
        ("acme.com", ["acme-com.mail.protection.outlook.com"], "microsoft365", True),
        ("hotmail.com", ["hotmail-com.olc.protection.outlook.com"], "outlook_consumer", False),
        ("yahoo.com", ["mta5.am0.yahoodns.net"], "yahoo", False),
        ("aol.com", [], "yahoo", False),
        ("acme.com", ["mx0a-001.pphosted.com"], "proofpoint", True),
        ("acme.com", ["us-smtp-inbound-1.mimecast.com"], "mimecast", True),
        ("acme.com", ["d123.ess.barracudanetworks.com"], "barracuda", True),
        ("acme.com", ["mx.zoho.com"], "zoho", True),
        ("acme.com", ["smtp.secureserver.net"], "godaddy", True),
        ("acme.com", ["mail.acme.com"], "self_hosted", True),
        ("acme.com", [], "self_hosted", True),
    ],
)
def test_fingerprint(domain, mx, name, probe):
    provider = fingerprint(domain, mx)
    assert (provider.name, provider.probe) == (name, probe)


def test_free_mail_and_roles():
    assert is_free_mail("Gmail.com") and is_free_mail("comcast.net")
    assert not is_free_mail("acme-logistics.com") and not is_free_mail(None)
    assert is_role("info") and is_role("Sales+eu") and not is_role("jane.doe")


def test_dns_error_subtypes():
    assert error_subtype(Timeout()) == "TIMEOUT"

    class Failure(NoNameservers):
        def __init__(self, text):
            super().__init__()
            self.text = text

        def __str__(self):
            return self.text

    assert error_subtype(Failure("All nameservers failed: SERVFAIL")) == "SERVFAIL"
    assert error_subtype(Failure("REFUSED")) == "REFUSED"
    assert error_subtype(Failure("no answer")) == "NO_NAMESERVERS"
    assert error_subtype(ValueError()) == "OTHER"


def test_lookup_records_subtype_and_timing():
    resolver = Mock()
    resolver.nameservers = ["192.0.2.53"]
    resolver.resolve.side_effect = Timeout()
    evidence = lookup_routing("example.org", resolver, budget=1)
    assert evidence.status == RoutingStatus.TIMEOUT
    assert evidence.error_subtype == "TIMEOUT"
    assert evidence.resolver == "192.0.2.53"
    assert evidence.elapsed_ms >= 0


def test_explicit_resolvers(monkeypatch):
    monkeypatch.setenv("OIKKO_DNS_RESOLVERS", "1.1.1.1, 8.8.8.8")
    assert routing._cached_resolver().nameservers == ["1.1.1.1", "8.8.8.8"]
    monkeypatch.setenv("OIKKO_DNS_RESOLVERS", "not-an-ip")
    with pytest.raises(ValueError):
        routing.configured_nameservers()
