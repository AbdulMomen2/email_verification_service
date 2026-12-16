"""Exercise mailbox decisions against an isolated SMTP fixture."""

import smtplib
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from socketserver import StreamRequestHandler, TCPServer
from threading import Thread
from time import monotonic

from oikko_email.feasibility import FIELDS
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence, classify_reply
from oikko_email.workflow import evaluate_address

LOOPBACK = "127.0.0.1"
UTF8_RECIPIENT = "δοκιμή@fixture.example.org"
CONTROL = "unassigned@fixture.example.org"

REPLIES = {
    "known@fixture.example.org": b"250 2.1.5 Recipient accepted",
    UTF8_RECIPIENT: b"250 2.1.5 Recipient accepted",
    CONTROL: b"550 5.1.1 Recipient not found",
    "greylist@fixture.example.org": b"451 4.7.1 Greylisted; try again later",
    "blocked@fixture.example.org": b"550 5.7.1 Policy refusal",
    "ambiguous@fixture.example.org": b"550 Recipient rejected",
    "full@fixture.example.org": b"452 4.2.2 Mailbox full",
}


class FixtureHandler(StreamRequestHandler):
    """Minimal SMTP dialogue. The fixture never accepts message content."""

    def handle(self) -> None:
        self.connection.settimeout(2)
        self.wfile.write(b"220 oikko fixture\r\n")
        sender_set = False
        utf8 = False
        while line := self.rfile.readline(1024):
            command, _, argument = line.strip().partition(b" ")
            command = command.upper()
            if command in {b"EHLO", b"HELO"}:
                reply = b"250 oikko fixture"
                if command == b"EHLO" and self.server.advertise_smtputf8:
                    reply = b"250-oikko fixture\r\n250 SMTPUTF8"
            elif command == b"MAIL":
                sender_set = True
                utf8 = b"SMTPUTF8" in argument.upper().split()
                reply = b"250 2.1.0 Sender accepted"
            elif command == b"RCPT" and sender_set:
                recipient = argument.removeprefix(b"TO:").strip(b"<>").decode("utf-8", "replace")
                if not recipient.isascii() and not utf8:
                    self.wfile.write(b"553 5.6.7 SMTPUTF8 required\r\n")
                    continue
                if recipient.endswith("@catchall.example.org"):
                    reply = b"250 2.1.5 Recipient accepted"
                elif (
                    recipient == "greylist@fixture.example.org"
                    and self.server.accept_after_greylist
                ):
                    reply = (
                        b"250 2.1.5 Recipient accepted"
                        if self.server.greylist_seen
                        else REPLIES[recipient]
                    )
                    self.server.greylist_seen = True
                else:
                    reply = REPLIES.get(recipient, b"550 5.1.1 Recipient not found")
            elif command == b"QUIT":
                self.wfile.write(b"221 Closing\r\n")
                return
            else:
                reply = b"502 Command disabled"
            self.wfile.write(reply + b"\r\n")


@contextmanager
def fixture_server(*, advertise_smtputf8: bool = False, accept_after_greylist: bool = False):
    with TCPServer((LOOPBACK, 0), FixtureHandler) as server:
        server.advertise_smtputf8 = advertise_smtputf8
        server.accept_after_greylist = accept_after_greylist
        server.greylist_seen = False
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join()


def probe_fixture(address: str, port: int) -> MailboxEvidence:
    if not supports_fixture(address):
        raise ValueError("Only built-in fixture addresses are allowed")

    try:
        with smtplib.SMTP(LOOPBACK, port, local_hostname="fixture.example.org", timeout=1) as smtp:
            smtp.ehlo_or_helo_if_needed()
            requires_utf8 = inspect_address(address).requires_smtputf8
            if requires_utf8 and not smtp.has_extn("smtputf8"):
                return MailboxEvidence.SMTPUTF8_UNSUPPORTED
            options = ["SMTPUTF8"] if requires_utf8 else []
            sender_code, _ = smtp.mail("probe@fixture.example.org", options=options)
            if not 200 <= sender_code < 300:
                return MailboxEvidence.INCONCLUSIVE
            first = classify_reply(*smtp.rcpt(address))
            if first != MailboxEvidence.ACCEPTED_UNCONFIRMED:
                return first
            control = f"unassigned@{address.rsplit('@', 1)[1]}"
            second = classify_reply(*smtp.rcpt(control))
            if second == MailboxEvidence.ACCEPTED_UNCONFIRMED:
                return MailboxEvidence.CATCH_ALL
            if second == MailboxEvidence.NOT_FOUND:
                return MailboxEvidence.ACCEPTED
            return first
    except (OSError, smtplib.SMTPException):
        return MailboxEvidence.TEMPORARY_FAILURE


@dataclass(frozen=True)
class Case:
    label: str
    address: str
    truth: str


CASES = (
    Case("accepted", "known@fixture.example.org", "good"),
    Case("missing", CONTROL, "bad"),
    Case("catch-all", "known@catchall.example.org", "good"),
    Case("catch-all-missing", "unassigned@catchall.example.org", "bad"),
    Case("greylisted", "greylist@fixture.example.org", "good"),
    Case("policy", "blocked@fixture.example.org", "good"),
    Case("ambiguous", "ambiguous@fixture.example.org", "bad"),
    Case("mailbox-full", "full@fixture.example.org", "good"),
)


def run_lab() -> tuple[list[dict], list[dict]]:
    rows = []
    details = []
    with fixture_server() as port:
        for case in CASES:
            started = monotonic()
            decision = evaluate_address(
                inspect_address(case.address),
                lambda _: "MX_PRESENT",
                None,
                partial(probe_fixture, port=port),
            )
            evidence = MailboxEvidence(decision.reason_codes[-1])
            result = {
                MailboxEvidence.ACCEPTED: "accepted",
                MailboxEvidence.NOT_FOUND: "rejected",
                MailboxEvidence.CATCH_ALL: "catch_all",
            }.get(evidence, "unknown")
            rows.append(
                dict(
                    zip(
                        FIELDS,
                        (
                            case.label,
                            "synthetic-loopback",
                            "controlled",
                            case.truth,
                            "local-smtp-fixture",
                            result,
                            int((monotonic() - started) * 1000),
                            "0",
                        ),
                        strict=True,
                    )
                )
            )
            details.append(
                {
                    "case_id": case.label,
                    "evidence": evidence,
                    "decision": decision.campaign_decision,
                    "action": decision.recommended_action,
                    "reason_codes": decision.reason_codes,
                }
            )
    return rows, details


def supports_fixture(address: str) -> bool:
    return address in REPLIES or address in {
        "known@catchall.example.org",
        "unassigned@catchall.example.org",
    }
