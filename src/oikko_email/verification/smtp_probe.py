"""Live SMTP RCPT probe. It never sends a message.

One session per domain: EHLO, optional STARTTLS, MAIL FROM, a control RCPT for a
random address (catch-all detection), then up to `max_rcpt` real recipients, then
QUIT. DATA is never issued. The design follows the probe used by open-source
verifiers (Reacher/check-if-email-exists, AfterShip email-verifier), with Oikko's
rule that anything inconclusive stays UNKNOWN.

Connections go only to the public MX addresses already validated by
`routing.lookup_routing`, so the probe never resolves names on its own.
"""

import re
import secrets
import smtplib
import socket
import ssl
import string
from collections.abc import Callable, Sequence
from copy import copy
from dataclasses import dataclass, field
from functools import partial
from time import monotonic

from oikko_email import settings
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence, classify_rcpt, enhanced_code
from oikko_email.verification.routing import MailRoute, is_public_destination

TRANSIENT = frozenset(
    {
        MailboxEvidence.TEMPORARY_FAILURE,
        MailboxEvidence.GREYLISTED,
        MailboxEvidence.RATE_LIMITED,
        MailboxEvidence.TIMEOUT,
    }
)


REFUSED = frozenset(
    {
        MailboxEvidence.POLICY_BLOCKED,
        MailboxEvidence.INFRA_ERROR,
        MailboxEvidence.RATE_LIMITED,
    }
)
# A server naming the blocklist that has our address.
LISTED = re.compile(r"spamhaus|barracuda|spamcop|sorbs|\brbl\b|dnsbl|block ?list|blacklist", re.I)


class SessionDeadline(Exception):
    """The whole session ran past `session_timeout` (spec SMTP-4)."""


@dataclass(frozen=True)
class ProbeIdentity:
    helo: str
    mail_from: str


@dataclass(frozen=True)
class RcptReply:
    code: int | None
    reply: str
    evidence: MailboxEvidence
    enhanced: str | None = None
    latency_ms: int = 0


@dataclass(frozen=True)
class DomainProbe:
    """Everything one SMTP session learned about a domain and its recipients."""

    domain: str
    mx_host: str | None = None
    mx_ip: str | None = None
    banner: str = ""
    tls: bool = False
    smtputf8: bool = False
    catch_all: bool | None = None
    control: RcptReply | None = None
    control_address: str | None = None
    replies: dict[str, RcptReply] = field(default_factory=dict)
    evidence: dict[str, MailboxEvidence] = field(default_factory=dict)
    error: str | None = None
    attempts: tuple[str, ...] = ()
    elapsed_ms: int = 0
    probe_ip: str | None = None  # our source address, for the attempt history (SMTP-6)
    slowest_ms: int = 0
    tarpit: bool = False  # some reply took longer than the tarpit threshold


def refusal(probe: DomainProbe) -> tuple[bool, str | None]:
    """Did this server refuse *us*, and the reply in which it names a blocklist, if any."""
    facts = set(probe.evidence.values())
    if probe.control:
        facts.add(probe.control.evidence)
    # Turned away before any recipient: at the greeting or at MAIL FROM.
    early = (probe.error or "").startswith(("banner", "MAIL FROM"))
    if not early and not facts & REFUSED:
        return False, None
    texts = [probe.banner if early else "", probe.error or ""]
    texts += [reply.reply for reply in probe.replies.values()]
    texts += [probe.control.reply] if probe.control else []
    return True, next((text for text in texts if LISTED.search(text)), None)


def _has_ipv6() -> bool:
    """Whether this host has an IPv6 route. Connecting a UDP socket sends nothing."""
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
            probe.connect(("2001:4860:4860::8888", 53))
            return True
    except OSError:
        return False


def _reachable(addresses: Sequence[str]) -> list[str]:
    """IPv4 first: receivers judge it by the reverse DNS and reputation we manage. IPv6 only
    where this host can use it; Microsoft lists its IPv6 addresses first."""
    four = [ip for ip in addresses if ":" not in ip]
    six = [ip for ip in addresses if ":" in ip]
    return four + (six if six and _has_ipv6() else [])


def control_address(domain: str, length: int | None = None) -> str:
    """A random local part that matches no name pattern (spec SMTP-3).

    It starts with a letter and mixes in digits, so no person-name pattern produces it.
    """
    length = max(12, length or settings.get("smtp.control_local_part_length", 14))
    letters = string.ascii_lowercase
    alphabet = letters + string.digits
    body = [secrets.choice(alphabet) for _ in range(length - 2)]
    local = secrets.choice(letters) + secrets.choice(string.digits) + "".join(body)
    return f"{local}@{domain}"


def _text(message: bytes | str) -> str:
    if isinstance(message, bytes):
        message = message.decode("utf-8", "replace")
    return " ".join(message.split())[:300]


def combine(target: MailboxEvidence, catch_all: bool | None) -> MailboxEvidence:
    """Combine a recipient reply with what the control address revealed."""
    if target != MailboxEvidence.ACCEPTED_UNCONFIRMED:
        return target
    if catch_all is True:
        return MailboxEvidence.CATCH_ALL
    if catch_all is False:
        return MailboxEvidence.ACCEPTED
    return MailboxEvidence.ACCEPTED_UNCONFIRMED


class SmtpProber:
    def __init__(
        self,
        identity: ProbeIdentity,
        *,
        port: int = 25,
        connect_timeout: float | None = None,
        command_timeout: float | None = None,
        session_timeout: float | None = None,
        max_rcpt: int | None = None,
        starttls: bool = True,
        allow_private: bool = False,
        smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP,
    ) -> None:
        smtp = settings.get("smtp")
        self.identity = identity
        self.port = port
        self.connect_timeout = connect_timeout or smtp["connect_timeout_s"]
        self.command_timeout = command_timeout or smtp["command_timeout_s"]
        self.session_timeout = session_timeout or smtp["session_timeout_s"]
        self.tarpit_ms = smtp["tarpit_threshold_ms"]
        self.max_rcpt = max_rcpt or smtp["max_rcpt_per_session"]
        self.starttls = starttls
        self.allow_private = allow_private
        self.smtp_factory = smtp_factory

    def through(self, address) -> "SmtpProber":
        """The same prober, connecting from one of our other addresses."""
        prober = copy(self)
        prober.identity = address.identity
        if address.source_ip:
            prober.smtp_factory = partial(self.smtp_factory, source_address=(address.source_ip, 0))
        return prober

    def probe_domain(
        self,
        domain: str,
        routes: Sequence[MailRoute],
        addresses: Sequence[str],
        *,
        known_catch_all: bool | None = None,
        control: str | None = None,
    ) -> DomainProbe:
        """Probe up to `max_rcpt` addresses of one domain, trying MX hosts in preference order.

        `control` is the random address of an earlier session that was told to come back."""
        started = monotonic()
        batch = list(dict.fromkeys(addresses))[: self.max_rcpt]
        attempts: list[str] = []
        last: DomainProbe | None = None
        for route in sorted(routes, key=lambda item: item.preference):
            for ip in _reachable(route.addresses)[:2]:
                if not self.allow_private and not is_public_destination(ip):
                    attempts.append(f"{route.exchange}: skipped non-public address")
                    continue
                result = self._session(domain, route.exchange, ip, batch, known_catch_all, control)
                attempts.append(f"{route.exchange} [{ip}]: {result.error or 'completed'}")
                last = result
                # Move to the next MX only if this one could not be reached or talked to.
                if result.error is None or result.replies:
                    return self._finish(result, attempts, started)
        if last is None:
            last = DomainProbe(domain, error="no reachable MX address")
        evidence = {address: MailboxEvidence.TIMEOUT for address in batch}
        last = DomainProbe(**{**last.__dict__, "evidence": {**evidence, **last.evidence}})
        return self._finish(last, attempts, started)

    @staticmethod
    def _finish(result: DomainProbe, attempts: list[str], started: float) -> DomainProbe:
        values = {**result.__dict__}
        values["attempts"] = tuple(attempts)
        values["elapsed_ms"] = int((monotonic() - started) * 1000)
        return DomainProbe(**values)

    def _session(
        self,
        domain: str,
        host: str,
        ip: str,
        batch: list[str],
        known_catch_all: bool | None,
        control_email: str | None = None,
    ) -> DomainProbe:
        state: dict = {"domain": domain, "mx_host": host, "mx_ip": ip}
        replies: dict[str, RcptReply] = {}
        evidence: dict[str, MailboxEvidence] = {}
        started = monotonic()
        slowest = [0]
        smtp = None

        def timed(call, *args, **kwargs):
            if monotonic() - started > self.session_timeout:
                raise SessionDeadline
            began = monotonic()
            value = call(*args, **kwargs)
            slowest[0] = max(slowest[0], int((monotonic() - began) * 1000))
            return value

        def rcpt(address: str) -> RcptReply:
            began = monotonic()
            code, message = timed(smtp.rcpt, address)
            return RcptReply(
                code,
                _text(message),
                classify_rcpt(code, message),
                enhanced_code(message),
                int((monotonic() - began) * 1000),
            )

        try:
            smtp = self.smtp_factory(
                timeout=self.connect_timeout, local_hostname=self.identity.helo
            )
            code, banner = timed(smtp.connect, ip, self.port)
            state["banner"] = f"{code} {_text(banner)}"
            if smtp.sock is not None:
                try:
                    state["probe_ip"] = smtp.sock.getsockname()[0]
                except OSError:
                    pass
            if code != 220:
                fact = classify_rcpt(code, banner)
                if fact in {MailboxEvidence.NOT_FOUND, MailboxEvidence.DISABLED}:
                    fact = MailboxEvidence.POLICY_BLOCKED
                if fact in {MailboxEvidence.INCONCLUSIVE, MailboxEvidence.CANNOT_VERIFY}:
                    fact = MailboxEvidence.TEMPORARY_FAILURE
                return self._all(state, batch, fact, f"banner {code}", slowest[0])
            if smtp.sock is not None:
                smtp.sock.settimeout(self.command_timeout)
            timed(smtp.ehlo_or_helo_if_needed)
            if self.starttls and smtp.has_extn("starttls"):
                try:
                    context = ssl.create_default_context()
                    # Opportunistic TLS: MX certificates rarely match, and no secret is sent.
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                    # We connect by address; smtplib needs the name for the TLS handshake.
                    smtp._host = host.rstrip(".")
                    code, _ = timed(smtp.starttls, context=context)
                    state["tls"] = code == 220
                    timed(smtp.ehlo)
                except (smtplib.SMTPException, ssl.SSLError, OSError, ValueError):
                    smtp.close()
                    smtp = self.smtp_factory(
                        timeout=self.connect_timeout, local_hostname=self.identity.helo
                    )
                    timed(smtp.connect, ip, self.port)
                    timed(smtp.ehlo_or_helo_if_needed)
            utf8 = smtp.has_extn("smtputf8")
            state["smtputf8"] = utf8
            needs_utf8 = {a for a in batch if inspect_address(a).requires_smtputf8}
            for address in needs_utf8 if not utf8 else ():
                evidence[address] = MailboxEvidence.SMTPUTF8_UNSUPPORTED
            options = ["SMTPUTF8"] if utf8 and needs_utf8 else []
            code, message = timed(smtp.mail, self.identity.mail_from, options=options)
            if not 200 <= code < 300:
                fact = classify_rcpt(code, message)
                if fact in {MailboxEvidence.NOT_FOUND, MailboxEvidence.DISABLED}:
                    fact = MailboxEvidence.POLICY_BLOCKED
                if fact in {MailboxEvidence.INCONCLUSIVE, MailboxEvidence.CANNOT_VERIFY}:
                    fact = MailboxEvidence.TEMPORARY_FAILURE
                return self._all(
                    state, batch, fact, f"MAIL FROM {code} {_text(message)}", slowest[0]
                )

            catch_all, control = known_catch_all, None
            if catch_all is None:
                state["control_address"] = control_email or control_address(domain)
                control = rcpt(state["control_address"])
                state["control"] = control
                if control.evidence == MailboxEvidence.ACCEPTED_UNCONFIRMED:
                    catch_all = True
                elif control.evidence in {MailboxEvidence.NOT_FOUND, MailboxEvidence.DISABLED}:
                    catch_all = False
                if control.code == 421:
                    fact = (
                        control.evidence
                        if control.evidence in TRANSIENT | {MailboxEvidence.POLICY_BLOCKED}
                        else MailboxEvidence.TEMPORARY_FAILURE
                    )
                    return self._all(state, batch, fact, "421 closed", slowest[0])
            state["catch_all"] = catch_all

            for index, address in enumerate(batch):
                if address in evidence:
                    continue
                reply = rcpt(address)
                replies[address] = reply
                evidence[address] = combine(reply.evidence, catch_all)
                later = control is not None and control.evidence in TRANSIENT
                if later and evidence[address] == MailboxEvidence.ACCEPTED_UNCONFIRMED:
                    # A yes means something only once the random address has its answer too.
                    evidence[address] = MailboxEvidence.GREYLISTED
                if reply.code == 421:
                    rest_fact = (
                        reply.evidence
                        if reply.evidence in TRANSIENT | {MailboxEvidence.POLICY_BLOCKED}
                        else MailboxEvidence.TEMPORARY_FAILURE
                    )
                    for rest in batch[index + 1 :]:
                        evidence.setdefault(rest, rest_fact)
                    break
            try:
                smtp.rset()
                smtp.quit()
            except (smtplib.SMTPException, OSError):
                pass
            return DomainProbe(
                **state,
                replies=replies,
                evidence=evidence,
                slowest_ms=slowest[0],
                tarpit=slowest[0] > self.tarpit_ms,
            )
        except SessionDeadline:
            error = "session deadline"
        except smtplib.SMTPServerDisconnected as failure:
            # smtplib reports a read timeout as a disconnect.
            timed_out = isinstance(failure.__context__, TimeoutError)
            error = "timeout" if timed_out else "server disconnected"
        except TimeoutError:
            error = "timeout"
        except ConnectionRefusedError:
            error = "connection refused"
        except (OSError, smtplib.SMTPException, ValueError) as failure:
            error = type(failure).__name__
        finally:
            if smtp is not None:
                try:
                    smtp.close()
                except OSError:
                    pass
        for address in batch:
            evidence.setdefault(address, MailboxEvidence.TIMEOUT)
        return DomainProbe(
            **state,
            replies=replies,
            evidence=evidence,
            error=error,
            slowest_ms=slowest[0],
            tarpit=slowest[0] > self.tarpit_ms or error in {"timeout", "session deadline"},
        )

    @staticmethod
    def _all(
        state: dict, batch: list[str], fact: MailboxEvidence, error: str, slowest: int = 0
    ) -> DomainProbe:
        return DomainProbe(
            **state,
            evidence={address: fact for address in batch},
            error=error,
            slowest_ms=slowest,
        )
