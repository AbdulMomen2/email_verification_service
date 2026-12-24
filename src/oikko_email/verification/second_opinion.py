"""A second opinion on addresses our own checks cannot settle (catch-all servers).

On a server that accepts every address, an SMTP check proves nothing. Some providers judge
such addresses from data they hold (their own sending results); we ask one of them about our
best few candidates and keep its answer as a separate, named fact. The verdict stays ours:
an address counts as confirmed only when the provider says so, and its name is in the reasons.

The provider is an external service behind `SecondOpinion`, so tests and other providers can
stand in. A failure, a slow answer or a refusal is `unknown`, never an error.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

VERIFIED, INVALID, UNKNOWN = "verified", "invalid", "unknown"


@dataclass(frozen=True)
class Opinion:
    status: str  # verified, invalid or unknown
    provider: str
    catch_all: bool | None = None

    @property
    def reason(self) -> str:
        return f"second_opinion:{self.provider}:{self.status}"


class SecondOpinion(Protocol):
    name: str

    def check(self, address: str) -> Opinion: ...


class InstantlyOpinion:
    """Instantly's email verification (POST /api/v2/email-verification, then polling while
    the answer is pending). About 0.125 to 0.25 Instantly credits per address."""

    name = "instantly"
    URL = "https://api.instantly.ai/api/v2/email-verification"

    def __init__(
        self,
        key: str,
        *,
        wait_s: float = 30,
        poll_s: float = 5,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {key}"}
        self.wait_s = wait_s
        self.poll_s = poll_s
        self._client = client or httpx.Client(timeout=20)
        self._sleep = sleep

    def check(self, address: str) -> Opinion:
        try:
            response = self._client.post(self.URL, json={"email": address}, headers=self._headers)
            waited = 0.0
            body = response.json() if response.status_code == 200 else {}
            while body.get("verification_status") == "pending" and waited < self.wait_s:
                self._sleep(self.poll_s)
                waited += self.poll_s
                again = self._client.get(f"{self.URL}/{address}", headers=self._headers)
                body = again.json() if again.status_code == 200 else body
            if response.status_code != 200:
                logger.warning("second_opinion_refused status=%d", response.status_code)
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("second_opinion_failed error=%s", type(error).__name__)
            return Opinion(UNKNOWN, self.name)
        status = {"verified": VERIFIED, "invalid": INVALID}.get(
            body.get("verification_status"), UNKNOWN
        )
        catch_all = body.get("catch_all")
        return Opinion(status, self.name, catch_all if isinstance(catch_all, bool) else None)


def from_environment(environ) -> SecondOpinion | None:
    """`OIKKO_INSTANTLY_API_KEY` turns on Instantly as the second opinion."""
    key = (environ.get("OIKKO_INSTANTLY_API_KEY") or "").strip()
    return InstantlyOpinion(key) if key else None
