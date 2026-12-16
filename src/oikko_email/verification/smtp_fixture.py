"""Controlled loopback SMTP server for probe tests, demos and the benchmark.

It answers like common real servers (Postfix, Google, Microsoft 365, catch-all
hosts, throttling hosts) and records every command. It refuses DATA and counts any
attempt, so tests can assert that the probe never sends a message.
"""

import threading
import time
from contextlib import contextmanager
from socketserver import StreamRequestHandler, ThreadingTCPServer

from oikko_email.verification.routing import MailRoute, RoutingEvidence, RoutingStatus

LOOPBACK = "127.0.0.1"

MAILBOXES = {
    "known@fixture.example.org": b"250 2.1.5 OK",
    "jane.doe@fixture.example.org": b"250 2.1.5 OK",
    "jdoe@people.example.org": b"250 2.1.5 OK",
    "greylist@fixture.example.org": b"451 4.7.1 Greylisted, please try again later",
    "blocked@fixture.example.org": b"550 5.7.1 Message rejected due to local policy",
    "ambiguous@fixture.example.org": b"550 Recipient rejected",
    "full@fixture.example.org": b"452 4.2.2 Mailbox full",
    "nouser@legacy.example.org": b"550 No such user here",
    "owner@m365.example.org": b"250 2.1.5 Recipient OK",
}
DEFAULT_REJECT = {
    "fixture.example.org": b"550 5.1.1 The email account that you tried to reach does not exist",
    "people.example.org": b"550 5.1.1 User unknown",
    "legacy.example.org": b"550 No such user here",
    "m365.example.org": b"550 5.4.1 Recipient address rejected: Access denied",
}
ACCEPT_ALL = {"catchall.example.org"}
THROTTLE = {"busy.example.org"}
# Servers that give every recipient the same unhelpful answer.
SAME_REPLY = {
    "novrfy.example.org": b"252 2.1.5 Cannot verify user, will attempt delivery",
    "noptr.example.org": b"550 5.7.25 The sending IP does not have a PTR record set up",
    "wants-tls.example.org": b"530 5.7.0 Must issue a STARTTLS command first",
    "drops.example.org": b"",  # closes the connection without a word
    "slow.example.org": b"250 2.1.5 OK",  # answers after `slow_s`
}
# First asked to come back later, then accepted.
LATER = {"later@fixture.example.org"}
FIXTURE_DOMAINS = frozenset({*DEFAULT_REJECT, *ACCEPT_ALL, *THROTTLE, *SAME_REPLY})


class Handler(StreamRequestHandler):
    def handle(self) -> None:
        server = self.server
        self.connection.settimeout(5)
        with server.lock:
            server.active += 1
            server.sessions += 1
            server.max_active = max(server.max_active, server.active)
        try:
            self._dialogue(server)
        finally:
            with server.lock:
                server.active -= 1

    def _send(self, line: bytes) -> None:
        self.wfile.write(line + b"\r\n")

    def _dialogue(self, server) -> None:
        if server.delay_s:
            time.sleep(server.delay_s)
        self._send(server.banner)
        if not server.banner.startswith(b"220"):
            return
        sender = False
        utf8 = False
        while line := self.rfile.readline(2048):
            command, _, argument = line.strip().partition(b" ")
            command = command.upper()
            with server.lock:
                server.commands.append(command.decode("ascii", "replace"))
            if command in {b"EHLO", b"HELO"}:
                extensions = [b"oikko fixture"]
                if server.advertise_starttls:
                    extensions.append(b"STARTTLS")
                if server.advertise_smtputf8:
                    extensions.append(b"SMTPUTF8")
                if command == b"HELO":
                    extensions = extensions[:1]
                lines = [
                    b"250" + (b" " if i == len(extensions) - 1 else b"-") + ext
                    for i, ext in enumerate(extensions)
                ]
                self.wfile.write(b"\r\n".join(lines) + b"\r\n")
            elif command == b"STARTTLS" and server.tls_context:
                self._send(b"220 2.0.0 Ready to start TLS")
                self.connection = server.tls_context.wrap_socket(self.connection, server_side=True)
                self.rfile = self.connection.makefile("rb")
                self.wfile = self.connection.makefile("wb", buffering=0)
                with server.lock:
                    server.tls_sessions += 1
            elif command == b"STARTTLS":
                self._send(b"454 4.7.0 TLS not available due to temporary reason")
            elif command == b"MAIL":
                if server.mail_reply:
                    self._send(server.mail_reply)
                    continue
                sender = True
                utf8 = b"SMTPUTF8" in argument.upper().split()
                self._send(b"250 2.1.0 OK")
            elif command == b"RCPT" and sender:
                recipient = argument.split(b":", 1)[-1].strip().strip(b"<>").decode("utf-8")
                with server.lock:
                    asked_before = recipient in server.rcpts
                    server.rcpts.append(recipient)
                if not recipient.isascii() and not utf8:
                    self._send(b"553 5.6.7 SMTPUTF8 required")
                    continue
                domain = recipient.rsplit("@", 1)[-1].lower()
                if domain in THROTTLE:
                    self._send(b"421 4.7.0 Too many connections, closing")
                    return
                if domain in SAME_REPLY:
                    if domain == "slow.example.org":
                        time.sleep(server.slow_s)
                    if not SAME_REPLY[domain]:
                        return
                    self._send(SAME_REPLY[domain])
                    continue
                if recipient in LATER:
                    self._send(b"250 2.1.5 OK" if asked_before else b"451 4.7.1 Greylisted")
                    continue
                if domain in ACCEPT_ALL:
                    self._send(b"250 2.1.5 OK")
                    continue
                self._send(
                    MAILBOXES.get(recipient, DEFAULT_REJECT.get(domain, b"550 5.1.1 Unknown"))
                )
            elif command == b"DATA":
                with server.lock:
                    server.data_attempts += 1
                self._send(b"554 5.5.1 DATA refused by fixture")
            elif command == b"RSET":
                sender = False
                self._send(b"250 2.0.0 OK")
            elif command == b"QUIT":
                self._send(b"221 2.0.0 Bye")
                return
            else:
                self._send(b"502 5.5.2 Command not implemented")


class FixtureServer(ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, **options) -> None:
        super().__init__((LOOPBACK, 0), Handler)
        self.lock = threading.Lock()
        self.banner = options.get("banner", b"220 fixture.example.org ESMTP oikko fixture")
        self.mail_reply = options.get("mail_reply")
        self.tls_context = options.get("tls_context")
        self.tls_sessions = 0
        self.advertise_starttls = options.get("advertise_starttls", self.tls_context is not None)
        self.advertise_smtputf8 = options.get("advertise_smtputf8", True)
        self.delay_s = options.get("delay_s", 0)
        self.slow_s = options.get("slow_s", 0)
        self.commands: list[str] = []
        self.rcpts: list[str] = []
        self.data_attempts = 0
        self.active = 0
        self.max_active = 0
        self.sessions = 0

    @property
    def port(self) -> int:
        return self.server_address[1]


@contextmanager
def running_fixture(**options):
    server = FixtureServer(**options)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.daemon = True
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def fixture_routes(domain: str) -> tuple[MailRoute, ...]:
    return (MailRoute(f"mx.{domain}", 10, (LOOPBACK,)),)


def fixture_lookup(domain: str) -> RoutingEvidence:
    """DNS stand-in: fixture domains route to the loopback server, others do not exist."""
    if domain in FIXTURE_DOMAINS:
        return RoutingEvidence(RoutingStatus.MX_PRESENT, fixture_routes(domain))
    if domain == "nomx.example.org":
        return RoutingEvidence(RoutingStatus.NULL_MX)
    if domain == "dnsfail.example.org":
        return RoutingEvidence(RoutingStatus.TEMPORARY_FAILURE, error_subtype="SERVFAIL")
    return RoutingEvidence(RoutingStatus.DOMAIN_NOT_FOUND)


def fixture_verifier(server, **options):
    """A Verifier wired to the loopback fixture (no real DNS or network)."""
    from oikko_email.verification.engine import Verifier
    from oikko_email.verification.pacing import Pacer, PacingSettings
    from oikko_email.verification.smtp_probe import ProbeIdentity, SmtpProber

    prober = SmtpProber(
        ProbeIdentity("probe.oikko-probe.com", "verify@oikko-probe.com"),
        port=server.port,
        allow_private=True,
        connect_timeout=2,
    )
    pacer = options.pop("pacer", None) or Pacer(PacingSettings(), sleeper=lambda _: None)
    return Verifier(routing=fixture_lookup, prober=prober, pacer=pacer, **options)


def start_fixture(**options) -> FixtureServer:
    """Start a fixture server that lives for the rest of the process (demo mode)."""
    server = FixtureServer(**options)
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    ).start()
    return server
