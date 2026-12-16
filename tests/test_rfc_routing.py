from concurrent.futures import ThreadPoolExecutor
from socketserver import BaseRequestHandler, UDPServer
from threading import Thread

import dns.message
import dns.rcode
import dns.rrset
import pytest
from dns.resolver import LRUCache, Resolver

from oikko_email.verification.address import inspect_address
from oikko_email.verification.local_smtp import UTF8_RECIPIENT, fixture_server, probe_fixture
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.routing import (
    RoutingStatus,
    TenantRoutingCache,
    is_public_destination,
    lookup_routing,
)
from oikko_email.workflow import evaluate_address


@pytest.mark.parametrize(
    ("raw", "normalized", "utf8"),
    [
        ("A+Tag@example.org", "A+Tag@example.org", False),
        ('"a b"@example.org', '"a b"@example.org', False),
        ('"a@b"@example.org', '"a@b"@example.org', False),
        ("Sender <Mixed@bücher.de>", "Mixed@xn--bcher-kva.de", False),
        ("δοκιμή@bücher.de", "δοκιμή@xn--bcher-kva.de", True),
        ("a..b@example.org", None, False),
        ("a\r\n@example.org", None, False),
        ("a\0@example.org", None, False),
        ("a" * 65 + "@example.org", None, False),
    ],
)
def test_supported_address_grammar(raw, normalized, utf8):
    address = inspect_address(raw)
    assert address.normalized == normalized
    assert address.requires_smtputf8 is utf8


def test_domain_literal_is_recognized_as_outside_public_dns_policy():
    address = inspect_address("a@[127.0.0.1]")
    decision = evaluate_address(address, None, None)
    assert decision.verification_status == "UNKNOWN"
    assert decision.reason_codes == ("DOMAIN_LITERAL_UNSUPPORTED",)


def test_loopback_transport_negotiates_smtputf8_or_leaves_mailbox_unknown():
    with fixture_server(advertise_smtputf8=True) as port:
        assert probe_fixture(UTF8_RECIPIENT, port) == MailboxEvidence.ACCEPTED
    with fixture_server() as port:
        decision = evaluate_address(
            inspect_address(UTF8_RECIPIENT),
            lambda _: "MX_PRESENT",
            None,
            lambda address: probe_fixture(address, port),
        )
        assert decision.verification_status == "UNKNOWN"
        assert decision.routing_status == "MX_PRESENT"
        assert decision.reason_codes[-1] == "SMTPUTF8_UNSUPPORTED"


@pytest.mark.parametrize(
    "destination",
    [
        "127.0.0.1",
        "169.254.169.254",
        "10.0.0.1",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "::ffff:8.8.8.8",
        "64:ff9b::808:808",
        "2002::1",
        "2001::1",
        "ff02::1",
    ],
)
def test_non_public_and_translation_destinations_are_filtered(destination):
    assert not is_public_destination(destination)


def test_dns_wire_responses_and_resolver_ttl():
    answers = {
        ("normal.example.org.", "MX"): (60, "10 mx.example.org."),
        ("mx.example.org.", "A"): (60, "8.8.8.8"),
        ("mx.example.org.", "AAAA"): (60, "::1"),
        ("fallback.example.org.", "AAAA"): (0, "2606:4700:4700::1111"),
        ("null.example.org.", "MX"): (60, "0 ."),
        ("blocked.example.org.", "A"): (60, "169.254.169.254"),
        ("broken.example.org.", "MX"): (60, "10 missing.example.org."),
        ("mixed.example.org.", "MX"): (60, "0 .", "10 mx.example.org."),
    }
    seen = []

    class Responder(BaseRequestHandler):
        def handle(self):
            packet, sock = self.request
            question = dns.message.from_wire(packet)
            name = question.question[0].name.to_text()
            kind = dns.rdatatype.to_text(question.question[0].rdtype)
            seen.append((name, kind))
            response = dns.message.make_response(question)
            if name == "absent.example.org.":
                response.set_rcode(dns.rcode.NXDOMAIN)
            elif name == "error.example.org.":
                response.set_rcode(dns.rcode.SERVFAIL)
            elif (name, kind) in answers:
                ttl, *values = answers[name, kind]
                response.answer.append(dns.rrset.from_text(name, ttl, "IN", kind, *values))
            sock.sendto(response.to_wire(), self.client_address)

    with UDPServer(("127.0.0.1", 0), Responder) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:

            def new_resolver():
                resolver = Resolver(configure=False)
                resolver.nameservers = ["127.0.0.1"]
                resolver.port = server.server_address[1]
                resolver.cache = LRUCache(max_size=32)
                resolver.timeout = 0.2
                return resolver

            resolver = new_resolver()

            result = lookup_routing("normal.example.org", resolver)
            normal = result
            assert result.status == RoutingStatus.MX_PRESENT
            assert result.routes[0].addresses == ("8.8.8.8",)
            assert result.blocked_addresses == 1
            assert lookup_routing("normal.example.org", resolver) == result
            assert seen.count(("normal.example.org.", "MX")) == 1

            for _ in range(2):
                result = lookup_routing("fallback.example.org", resolver)
                assert result.status == RoutingStatus.IMPLICIT_MX
                assert result.routes[0].addresses == ("2606:4700:4700::1111",)
            assert seen.count(("fallback.example.org.", "AAAA")) == 2

            for label, status in {
                "null": RoutingStatus.NULL_MX,
                "blocked": RoutingStatus.DESTINATION_BLOCKED,
                "broken": RoutingStatus.MX_NO_ADDRESS,
                "mixed": RoutingStatus.MALFORMED_MX,
                "absent": RoutingStatus.DOMAIN_NOT_FOUND,
                "error": RoutingStatus.TEMPORARY_FAILURE,
            }.items():
                assert lookup_routing(f"{label}.example.org", resolver).status == status
            assert ("null.example.org.", "A") not in seen
            assert ("absent.example.org.", "AAAA") not in seen
            assert ("broken.example.org.", "A") not in seen

            shared = TenantRoutingCache(new_resolver)
            with ThreadPoolExecutor(8) as pool:
                results = list(
                    pool.map(lambda _: shared.lookup("alpha", "normal.example.org", 2), range(16))
                )
            assert all(item == normal for item in results)
            assert seen.count(("normal.example.org.", "MX")) == 2
            assert shared.lookup("beta", "normal.example.org", 2) == normal
            assert seen.count(("normal.example.org.", "MX")) == 3
            for _ in range(2):
                assert (
                    shared.lookup("alpha", "fallback.example.org", 2).status
                    == RoutingStatus.IMPLICIT_MX
                )
            assert seen.count(("fallback.example.org.", "AAAA")) == 4
        finally:
            server.shutdown()
            thread.join()
