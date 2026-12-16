"""One throttled request followed by a typed quota response for SDK acceptance."""

import hashlib

from starlette.responses import JSONResponse

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore

TOKEN = "local-sdk-smoke"
digest = hashlib.sha256(TOKEN.encode()).hexdigest()


class FixtureStore(JobStore):
    def active_jobs(self, tenant: str) -> int:
        return 0


app = create_app(jobs=FixtureStore(""), tenants={digest: "fixture"})
throttled = False


@app.middleware("http")
async def throttle_once(request, call_next):
    global throttled
    if request.url.path == "/api/v1/jobs/limits" and not throttled:
        if request.headers.get("Authorization") == f"Bearer {TOKEN}":
            throttled = True
            return JSONResponse(
                {"detail": "Fixture throttled the first request"},
                status_code=503,
                headers={"Retry-After": "1"},
            )
    return await call_next(request)
