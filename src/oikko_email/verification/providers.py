"""Mailbox-provider fingerprints and probe policy.

Providers differ in how honestly they answer an SMTP RCPT probe. Google answers
550 5.1.1 for missing users. Microsoft 365 often accepts at RCPT and bounces later,
and consumer Yahoo/AOL/Outlook.com accept everything at RCPT. Security gateways
(Proofpoint, Mimecast, Barracuda, ...) sit in front of the real mailbox server.

The table is matched on MX host suffixes (configured in defaults.toml), and on the
address domain for consumer mail. Pattern data was assembled from public MX
records and the provider lists of open-source verifiers (AfterShip email-verifier, MIT).
"""

from dataclasses import dataclass
from enum import StrEnum

from oikko_email import settings


class Kind(StrEnum):
    MAILBOX = "mailbox"
    CONSUMER = "consumer"
    GATEWAY = "gateway"
    HOSTING = "hosting"
    OTHER = "other"


@dataclass(frozen=True)
class Provider:
    name: str
    kind: Kind
    # False: RCPT answers carry no mailbox information; report UNKNOWN without probing.
    probe: bool = True
    # Per-MX politeness. Big providers tolerate more parallel sessions than small hosts.
    max_sessions: int = 1
    min_interval_s: float = 2.0
    # Default unverifiable verdict detail shown to users.
    note: str = ""


OTHER = Provider("self_hosted", Kind.OTHER)  # spec DOM-4: everything else

PROVIDERS = {
    "google": Provider(
        "google", Kind.MAILBOX, max_sessions=2, min_interval_s=1.0, note="Reliable 5.1.1 replies"
    ),
    "microsoft365": Provider(
        "microsoft365",
        Kind.MAILBOX,
        max_sessions=2,
        min_interval_s=1.0,
        note="Tenants differ; accept-all tenants are caught by the control address",
    ),
    "outlook_consumer": Provider(
        "outlook_consumer",
        Kind.CONSUMER,
        probe=False,
        note="Outlook.com/Hotmail accept at RCPT and bounce later",
    ),
    "yahoo": Provider("yahoo", Kind.CONSUMER, probe=False, note="Yahoo/AOL accept every RCPT"),
    "icloud": Provider("icloud", Kind.CONSUMER),
    "zoho": Provider("zoho", Kind.MAILBOX),
    "yandex": Provider("yandex", Kind.MAILBOX),
    "gmx": Provider("gmx", Kind.CONSUMER),
    "proton": Provider("proton", Kind.MAILBOX),
    "fastmail": Provider("fastmail", Kind.MAILBOX),
    "proofpoint": Provider("proofpoint", Kind.GATEWAY, note="Gateway; 5.7.x replies are policy"),
    "mimecast": Provider("mimecast", Kind.GATEWAY, note="Gateway; 5.7.x replies are policy"),
    "barracuda": Provider("barracuda", Kind.GATEWAY, note="Gateway; 5.7.x replies are policy"),
    "cisco": Provider("cisco", Kind.GATEWAY),
    "trendmicro": Provider("trendmicro", Kind.GATEWAY),
    "sophos": Provider("sophos", Kind.GATEWAY),
    "forcepoint": Provider("forcepoint", Kind.GATEWAY),
    "broadcom": Provider("broadcom", Kind.GATEWAY),
    "godaddy": Provider("godaddy", Kind.HOSTING),
    "ionos": Provider("ionos", Kind.HOSTING),
    "rackspace": Provider("rackspace", Kind.HOSTING),
    "namecheap": Provider("namecheap", Kind.HOSTING),
    "ovh": Provider("ovh", Kind.HOSTING),
}


def mx_suffixes() -> tuple[tuple[str, str], ...]:
    """MX host suffix → provider, from config (spec DOM-4). The first match wins."""
    return tuple(
        (entry["suffix"].lower(), entry["provider"])
        for entry in settings.get("providers.mx", [])
        if entry.get("provider") in PROVIDERS
    )


# Consumer mailbox domains (the address domain, not the MX).
CONSUMER_DOMAINS = {
    "outlook.com": "outlook_consumer",
    "hotmail.com": "outlook_consumer",
    "live.com": "outlook_consumer",
    "msn.com": "outlook_consumer",
    "hotmail.co.uk": "outlook_consumer",
    "outlook.co.uk": "outlook_consumer",
    "yahoo.com": "yahoo",
    "ymail.com": "yahoo",
    "rocketmail.com": "yahoo",
    "aol.com": "yahoo",
    "yahoo.co.uk": "yahoo",
    "yahoo.co.in": "yahoo",
    "gmail.com": "google",
    "googlemail.com": "google",
    "icloud.com": "icloud",
    "me.com": "icloud",
    "mac.com": "icloud",
}

# Free webmail: an address here is personal, so a person's work address cannot be
# derived from a pattern at this domain.
FREE_MAIL_DOMAINS = frozenset(
    {
        *CONSUMER_DOMAINS,
        "protonmail.com",
        "proton.me",
        "pm.me",
        "gmx.com",
        "gmx.net",
        "gmx.de",
        "web.de",
        "mail.com",
        "yandex.com",
        "yandex.ru",
        "zoho.com",
        "zohomail.com",
        "tutanota.com",
        "fastmail.com",
        "hey.com",
        "comcast.net",
        "att.net",
        "sbcglobal.net",
        "verizon.net",
        "bellsouth.net",
        "cox.net",
        "charter.net",
        "earthlink.net",
        "qq.com",
        "163.com",
        "126.com",
        "mail.ru",
        "rediffmail.com",
    }
)

ROLE_LOCAL_PARTS = frozenset(
    {
        "abuse", "accounts", "accounting", "admin", "administrator", "billing", "booking",
        "bookings", "careers", "contact", "contactus", "customerservice", "dispatch",
        "enquiries", "enquiry", "feedback", "finance", "hello", "help", "helpdesk", "hostmaster",
        "hr", "info", "inquiries", "inquiry", "invoices", "jobs", "legal", "mail", "marketing",
        "media", "noc", "no-reply", "noreply", "office", "operations", "ops", "orders",
        "postmaster", "press", "privacy", "quotes", "reception", "recruiting", "sales",
        "security", "service", "shipping", "support", "team", "webmaster",
    }
)  # fmt: skip


def fingerprint(domain: str | None, mx_hosts: tuple[str, ...] | list[str] = ()) -> Provider:
    """Classify by address domain first (consumer mail), then by the preferred MX host."""
    if domain and domain.lower() in CONSUMER_DOMAINS:
        return PROVIDERS[CONSUMER_DOMAINS[domain.lower()]]
    for host in mx_hosts:
        name = host.lower().rstrip(".")
        for suffix, provider in mx_suffixes():
            if name.endswith(suffix) or name == suffix.lstrip("."):
                return PROVIDERS[provider]
    return OTHER


def is_free_mail(domain: str | None) -> bool:
    return bool(domain) and domain.lower() in FREE_MAIL_DOMAINS


def is_role(local_part: str | None) -> bool:
    if not local_part:
        return False
    return local_part.lower().split("+", 1)[0] in ROLE_LOCAL_PARTS
