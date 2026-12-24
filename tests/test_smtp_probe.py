import ssl
import subprocess
import threading

import pytest

from oikko_email.verification import smtp_probe
from oikko_email.verification.identity import check_health
from oikko_email.verification.mailbox import MailboxEvidence as E
from oikko_email.verification.mailbox import classify_rcpt
from oikko_email.verification.pacing import CircuitOpen, Pacer, PacingSettings
from oikko_email.verification.routing import MailRoute
from oikko_email.verification.smtp_fixture import (
    LOOPBACK,
    fixture_routes,
    fixture_verifier,
    running_fixture,
)
from oikko_email.verification.smtp_probe import ProbeIdentity, SmtpProber, combine

IDENTITY = ProbeIdentity("probe.oikko-probe.com", "verify@oikko-probe.com")


def prober(port: int, **options) -> SmtpProber:
    return SmtpProber(IDENTITY, port=port, allow_private=True, connect_timeout=2, **options)


def test_probe_classifies_a_domain_in_one_session_and_never_sends_data():
    with running_fixture() as server:
        addresses = [
            "known@fixture.example.org",
            "missing@fixture.example.org",
            "greylist@fixture.example.org",
            "blocked@fixture.example.org",
            "ambiguous@fixture.example.org",
            "full@fixture.example.org",
        ]
        result = prober(server.port, max_rcpt=10).probe_domain(
            "fixture.example.org", fixture_routes("fixture.example.org"), addresses
        )
    assert result.error is None
    assert result.catch_all is False
    assert result.evidence == {
        "known@fixture.example.org": E.ACCEPTED,
        "missing@fixture.example.org": E.NOT_FOUND,
        "greylist@fixture.example.org": E.GREYLISTED,
        "blocked@fixture.example.org": E.POLICY_BLOCKED,
        "ambiguous@fixture.example.org": E.INCONCLUSIVE,
        "full@fixture.example.org": E.QUOTA,
    }
    assert server.sessions == 1
    assert server.data_attempts == 0
    assert "DATA" not in server.commands
    # The control address goes first (SMTP-3: 14 random lowercase alphanumerics that
    # match no name pattern), then the real recipients.
    control = server.rcpts[0].split("@")[0]
    assert len(control) == 14 and control.isalnum() and control.islower()
    assert any(char.isdigit() for char in control) and len(server.rcpts) == 7
    assert result.probe_ip and result.replies["missing@fixture.example.org"].enhanced == "5.1.1"


def test_default_session_carries_at_most_three_recipients():
    with running_fixture() as server:
        addresses = [f"user{n}@fixture.example.org" for n in range(5)]
        result = prober(server.port).probe_domain(
            "fixture.example.org", fixture_routes("fixture.example.org"), addresses
        )
    assert len(result.evidence) == 3 and len(server.rcpts) == 4  # control + 3 (SMTP-2)


def test_catch_all_domain_is_never_valid():
    with running_fixture() as server:
        result = prober(server.port).probe_domain(
            "catchall.example.org",
            fixture_routes("catchall.example.org"),
            ["a@catchall.example.org"],
        )
    assert result.catch_all is True
    assert result.evidence["a@catchall.example.org"] == E.CATCH_ALL


def test_known_catch_all_state_skips_the_control_address():
    with running_fixture() as server:
        prober(server.port).probe_domain(
            "fixture.example.org",
            fixture_routes("fixture.example.org"),
            ["known@fixture.example.org"],
            known_catch_all=False,
        )
    assert server.rcpts == ["known@fixture.example.org"]


@pytest.mark.parametrize(
    ("domain", "address", "expected"),
    [
        ("m365.example.org", "owner@m365.example.org", E.ACCEPTED),
        ("m365.example.org", "ghost@m365.example.org", E.NOT_FOUND),
        ("legacy.example.org", "nouser@legacy.example.org", E.NOT_FOUND),
    ],
)
def test_provider_specific_rejections(domain, address, expected):
    with running_fixture() as server:
        result = prober(server.port).probe_domain(domain, fixture_routes(domain), [address])
    assert result.evidence[address] == expected


def test_throttling_and_blocks_are_unknown_not_invalid():
    with running_fixture() as server:
        busy = prober(server.port).probe_domain(
            "busy.example.org", fixture_routes("busy.example.org"), ["x@busy.example.org"]
        )
    assert busy.evidence["x@busy.example.org"] in {E.POLICY_BLOCKED, E.TEMPORARY_FAILURE}
    with running_fixture(banner=b"554 5.7.1 Service unavailable; client host blocked") as server:
        blocked = prober(server.port).probe_domain(
            "fixture.example.org",
            fixture_routes("fixture.example.org"),
            ["known@fixture.example.org"],
        )
    assert blocked.evidence["known@fixture.example.org"] == E.POLICY_BLOCKED
    with running_fixture(mail_reply=b"550 5.7.1 Sender rejected by policy") as server:
        sender = prober(server.port).probe_domain(
            "fixture.example.org",
            fixture_routes("fixture.example.org"),
            ["known@fixture.example.org"],
        )
    assert sender.evidence["known@fixture.example.org"] == E.POLICY_BLOCKED


def test_unreachable_mx_falls_back_and_ends_unknown():
    routes = (MailRoute("dead.example.org", 5, (LOOPBACK,)),)
    result = SmtpProber(IDENTITY, port=1, allow_private=True, connect_timeout=1).probe_domain(
        "fixture.example.org", routes, ["known@fixture.example.org"]
    )
    assert result.evidence["known@fixture.example.org"] == E.TIMEOUT
    assert result.error


def test_failed_starttls_continues_in_plaintext():
    with running_fixture(advertise_starttls=True) as server:
        result = prober(server.port).probe_domain(
            "fixture.example.org",
            fixture_routes("fixture.example.org"),
            ["known@fixture.example.org"],
        )
    assert result.evidence["known@fixture.example.org"] == E.ACCEPTED
    assert result.tls is False


def test_smtputf8_negotiation():
    address = "δοκιμή@fixture.example.org"
    with running_fixture(advertise_smtputf8=False) as server:
        result = prober(server.port).probe_domain(
            "fixture.example.org", fixture_routes("fixture.example.org"), [address]
        )
    assert result.evidence[address] == E.SMTPUTF8_UNSUPPORTED
    assert address not in server.rcpts


def test_private_mx_addresses_are_refused_outside_tests():
    result = SmtpProber(IDENTITY).probe_domain(
        "fixture.example.org", fixture_routes("fixture.example.org"), ["known@fixture.example.org"]
    )
    assert result.evidence["known@fixture.example.org"] == E.TIMEOUT
    assert "non-public" in result.attempts[0]


def test_classify_rcpt_live_wording():
    assert classify_rcpt(550, b"No such user here") == E.NOT_FOUND
    assert classify_rcpt(550, b"5.4.1 Recipient address rejected: Access denied") == E.NOT_FOUND
    assert classify_rcpt(550, b"5.1.10 RESOLVER.ADR.RecipientNotFound") == E.NOT_FOUND
    assert classify_rcpt(554, b"Blocked by Spamhaus; user unknown") == E.POLICY_BLOCKED
    assert classify_rcpt(550, b"Recipient rejected") == E.INCONCLUSIVE
    assert combine(E.ACCEPTED_UNCONFIRMED, None) == E.ACCEPTED_UNCONFIRMED


# Spec 5.3: one row per reply class (code + enhanced code + text).
@pytest.mark.parametrize(
    ("code", "reply", "expected"),
    [
        (250, b"2.1.5 OK", E.ACCEPTED_UNCONFIRMED),
        (550, b"5.1.1 The email account that you tried to reach does not exist", E.NOT_FOUND),
        (553, b"5.1.0 Address rejected", E.NOT_FOUND),
        (550, b"5.1.10 RESOLVER.ADR.RecipientNotFound; not found", E.NOT_FOUND),
        (550, b"5.4.1 Recipient address rejected: Access denied", E.NOT_FOUND),
        (550, b"5.2.1 The email account that you tried to reach is disabled", E.DISABLED),
        (452, b"4.2.2 The email account that you tried to reach is over quota", E.QUOTA),
        (552, b"5.2.2 Mailbox full", E.QUOTA),
        (452, b"Too much mail stored for this mailbox", E.QUOTA),
        (450, b"4.2.0 Greylisted, try again", E.GREYLISTED),
        (451, b"4.7.1 Greylisting in action", E.GREYLISTED),
        (451, b"Temporary local problem", E.TEMPORARY_FAILURE),
        (421, b"4.7.28 Our system has detected an unusual rate", E.RATE_LIMITED),
        (450, b"4.2.1 The user you are trying to contact is receiving mail too quickly",
         E.RATE_LIMITED),
        (421, b"4.7.0 Try again later, closing connection (IP reputation)", E.POLICY_BLOCKED),
        (550, b"5.7.1 Our system has detected that this message is likely spam", E.POLICY_BLOCKED),
        (550, b"5.7.25 The IP address sending this message does not have a PTR record",
         E.INFRA_ERROR),
        (252, b"2.1.5 Cannot VRFY user, but will accept message", E.CANNOT_VERIFY),
        (550, b"Recipient rejected", E.INCONCLUSIVE),
        (550, b"5.5.1 User unknown", E.NOT_FOUND),
    ],
)  # fmt: skip
def test_reply_table(code, reply, expected):
    assert classify_rcpt(code, reply) == expected


@pytest.mark.parametrize("code", [421, 450, 451, 452, 454])
def test_no_4xx_is_ever_not_found(code):
    for text in (b"5.1.1 user unknown", b"4.1.1 user unknown", b"no such user"):
        assert classify_rcpt(code, text) not in {E.NOT_FOUND, E.DISABLED}


def test_pacer_spaces_sessions_per_domain_with_provider_overrides():
    slept = []
    now = [0.0]
    pacer = Pacer(
        PacingSettings(global_sessions=4, provider_overrides={"google": 10}),
        sleeper=slept.append,
        clock=lambda: now[0],
    )
    for _ in range(2):
        with pacer.slot("acme.example", "self_hosted"):
            pass
    assert slept == [60.0]  # PACE-1: one session a minute for an ordinary domain
    slept.clear()
    for _ in range(2):
        with pacer.slot("bigco.example", "google"):
            pass
    assert slept == [6.0]  # Google tolerates ten a minute


def test_pacer_allows_one_session_per_domain_at_a_time():
    pacer = Pacer(PacingSettings(global_sessions=4), sleeper=lambda _: None)
    barrier = threading.Barrier(3, timeout=2)

    def work():
        with pacer.slot("mx.example.org"):
            pass
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass

    threads = [threading.Thread(target=work) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()
    assert pacer.peak["mx.example.org"] == 1


def test_circuit_breaker_opens_and_recovers():
    now = [0.0]
    pacer = Pacer(
        PacingSettings(breaker_threshold=2, breaker_cooldown_s=60, domain_sessions_per_min=0),
        clock=lambda: now[0],
    )
    pacer.record("acme.example", "self_hosted", refused=True)
    pacer.record("acme.example", "self_hosted", refused=True)
    with pytest.raises(CircuitOpen):
        with pacer.slot("acme.example"):
            pass
    now[0] = 61
    with pacer.slot("acme.example"):
        pass


def test_rate_limit_reply_backs_off_and_provider_breaker_trips():
    now = [0.0]
    pacer = Pacer(
        PacingSettings(
            breaker_threshold=2,
            breaker_cooldown_s=60,
            rate_limit_backoff_s=900,
            domain_sessions_per_min=0,
        ),
        clock=lambda: now[0],
    )
    pacer.record("one.example", "google", rate_limited=True)
    with pytest.raises(CircuitOpen):
        with pacer.slot("one.example", "google"):
            pass
    for domain in ("a.example", "b.example", "c.example", "d.example"):
        pacer.record(domain, "microsoft365", refused=True)
    # Refusals across many domains of one provider pause that provider (INFRA-6).
    with pytest.raises(CircuitOpen):
        with pacer.slot("fresh.example", "microsoft365"):
            pass
    with pacer.slot("fresh.example", "google"):
        pass


def test_health_report():
    records = {
        "4.3.2.1.in-addr.arpa.": ["probe.oikko-probe.com"],
        "probe.oikko-probe.com": ["1.2.3.4"],
        "4.3.2.1.zen.spamhaus.org": ["127.0.0.11"],
    }
    report = check_health(
        IDENTITY,
        query=lambda name, kind: records.get(name, []),
        public_ip_query=lambda: "1.2.3.4",
        connect=lambda host, port, timeout: "220 mx.google.com ESMTP",
    )
    statuses = {check.name: check.status for check in report.checks}
    assert report.ready
    assert statuses["port_25"] == "pass" and statuses["ptr"] == "pass"
    assert statuses["dnsbl:zen.spamhaus.org"] == "warn"
    # A list that does not even know its own test entry is not answering us: not a clean bill.
    assert statuses["dnsbl:bl.spamcop.net"] == "unknown"
    records["2.0.0.127.bl.spamcop.net"] = ["127.0.0.2"]
    again = check_health(
        IDENTITY,
        query=lambda name, kind: records.get(name, []),
        public_ip_query=lambda: "1.2.3.4",
        connect=lambda host, port, timeout: "220 mx.google.com ESMTP",
    )
    assert {c.name: c.status for c in again.checks}["dnsbl:bl.spamcop.net"] == "pass"

    # Spamhaus ignores public resolvers; its own mirrors give the answer.
    mirror = {"2.0.0.127.zen.spamhaus.org": ["127.0.0.2"]}
    direct = check_health(
        IDENTITY,
        query=lambda name, kind: [] if "spamhaus" in name else records.get(name, []),
        public_ip_query=lambda: "1.2.3.4",
        connect=lambda host, port, timeout: "220 mx.google.com ESMTP",
        direct=lambda zone: (
            (lambda name, kind: mirror.get(name, [])) if "spamhaus" in zone else None
        ),
    )
    assert {c.name: c.status for c in direct.checks}["dnsbl:zen.spamhaus.org"] == "pass"

    def refuse(host, port, timeout):
        raise TimeoutError

    blocked = check_health(None, public_ip_query=lambda: None, connect=refuse)
    assert not blocked.ready
    assert {c.name for c in blocked.checks if c.status == "fail"} == {"identity", "port_25"}


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        ("novrfy.example.org", E.CANNOT_VERIFY),
        ("noptr.example.org", E.INFRA_ERROR),
        ("wants-tls.example.org", E.POLICY_BLOCKED),
        ("drops.example.org", E.TIMEOUT),
    ],
)
def test_servers_that_will_not_say(domain, expected):
    """Spec 12.2. None of these says anything about the mailbox, so the verdict is unknown."""
    with running_fixture() as server:
        result = prober(server.port).probe_domain(domain, fixture_routes(domain), [f"a@{domain}"])
        assert result.evidence[f"a@{domain}"] == expected
        verdict = fixture_verifier(server).verify_one(f"a@{domain}")
    assert verdict.status == "unknown" and not verdict.billable
    assert server.data_attempts == 0


def test_a_very_slow_server_times_out_and_is_not_invalid():
    with running_fixture(slow_s=1.5) as server:
        slow = prober(server.port, command_timeout=0.5).probe_domain(
            "slow.example.org", fixture_routes("slow.example.org"), ["a@slow.example.org"]
        )
    assert slow.evidence["a@slow.example.org"] == E.TIMEOUT and slow.tarpit


def test_greylisted_then_accepted_on_the_next_try():
    with running_fixture() as server:
        verifier = fixture_verifier(server)
        first = verifier.verify_one("later@fixture.example.org")
        second = verifier.verify_one("later@fixture.example.org")
    assert (first.status, first.sub_status, first.final) == ("unknown", "greylisted", False)
    assert (second.status, second.final) == ("valid", True)


@pytest.fixture(scope="module")
def tls_context(tmp_path_factory):
    folder = tmp_path_factory.mktemp("tls")
    made = subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj",
         "/CN=mx.example.org", "-keyout", folder / "key.pem", "-out", folder / "cert.pem"],
        capture_output=True,
    )  # fmt: skip
    if made.returncode:
        pytest.skip("openssl is needed for a test certificate")
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return context


def test_encrypted_session_gives_the_same_answers(tls_context):
    """Real servers offer STARTTLS; certificates that match nothing are normal for mail."""
    with running_fixture(tls_context=tls_context) as server:
        route = MailRoute("mx.fixture.example.org.", 10, (LOOPBACK,))
        result = prober(server.port).probe_domain(
            "fixture.example.org", (route,), ["known@fixture.example.org", "no@fixture.example.org"]
        )
    assert result.tls and result.error is None and server.tls_sessions == 1
    assert result.evidence == {
        "known@fixture.example.org": E.ACCEPTED,
        "no@fixture.example.org": E.NOT_FOUND,
    }


def test_ipv6_is_used_only_where_it_works(monkeypatch):
    addresses = ("2001:db8::1", "2001:db8::2", "192.0.2.1", "192.0.2.2")
    monkeypatch.setattr(smtp_probe, "_has_ipv6", lambda: False)
    assert smtp_probe._reachable(addresses) == ["192.0.2.1", "192.0.2.2"]
    monkeypatch.setattr(smtp_probe, "_has_ipv6", lambda: True)
    assert smtp_probe._reachable(addresses) == ["192.0.2.1", "192.0.2.2", *addresses[:2]]
    assert smtp_probe._reachable(("2001:db8::1",)) == ["2001:db8::1"]


def test_a_listed_sender_domain_fails_health_and_stops_probing():
    from oikko_email.verification.identity import _domain_blocklists, _identity_domains

    identity = ProbeIdentity("probe.example.org", "verify@check.example.org")
    assert _identity_domains(identity) == ["probe.example.org", "check.example.org"]
    assert _identity_domains(ProbeIdentity("[1.2.3.4]", "v@check.example.org")) == [
        "check.example.org"
    ]
    listed = {
        "check.example.org.dbl.spamhaus.org": ["127.0.1.2"],
        "dbltest.com.dbl.spamhaus.org": ["127.0.1.2"],
    }
    checks = _domain_blocklists(_identity_domains(identity), lambda n, k: listed.get(n, []))
    assert {c.name: c.status for c in checks} == {
        "dbl:probe.example.org": "pass",
        "dbl:check.example.org": "fail",
    }
    # A list that ignores us is unknown, never a clean bill of health.
    silent = _domain_blocklists(["check.example.org"], lambda n, k: [])
    assert silent[0].status == "unknown"
