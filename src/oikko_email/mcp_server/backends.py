"""Backends for MCP tools: in-process engines, or a hosted Oikko API."""

import threading
from collections import Counter
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from oikko_email.finder.engine import PersonQuery
from oikko_email.ingest import Mapping, detect_mapping, read_table, records

CURRENT_TENANT: ContextVar[str] = ContextVar("oikko_mcp_tenant", default="mcp-local")
MAX_INLINE_ROWS = 2_000
MAX_FILE_BYTES = 64 * 1024 * 1024


def _steps(items: list[dict]) -> list[str]:
    """Compact, model-friendly evidence trail."""
    return [f"{step['name']}: {step['outcome']} — {step['detail']}" for step in items]


def summarize_verification(result: dict) -> dict:
    keys = (
        "request_id", "email", "status", "sub_status", "confidence", "reasons",
        "did_you_mean", "is_catch_all", "free_provider", "role", "disposable", "mx_host",
        "provider_class", "smtp_code", "enhanced_code", "retry_after_seconds", "final",
        "from_cache", "billable", "verified_at",
    )  # fmt: skip
    summary = {key: result.get(key) for key in keys}
    summary["steps"] = _steps(result.get("steps", []))
    return summary


def summarize_find(result: dict) -> dict:
    keys = (
        "request_id", "status", "sub_status", "email", "confidence", "reasons", "pattern",
        "source", "mail_domain", "provider_class", "is_catch_all", "evidence", "final",
        "retry_after_seconds", "billable", "name",
    )  # fmt: skip
    summary = {key: result.get(key) for key in keys}
    verification = result.get("verification") or {}
    summary["verifier_status"] = verification.get("status")
    summary["verifier_sub_status"] = verification.get("sub_status")
    summary["candidates_tried"] = [
        f"{c['email']} → {c['status']} ({c['sub_status']})" for c in result.get("candidates", [])
    ]
    summary["steps"] = _steps(result.get("steps", []))
    return summary


def _person(person: dict) -> PersonQuery:
    """Accept the spec's field names (company_domain, company_name) and short ones."""
    values = dict(person)
    if values.get("company_domain") and not values.get("domain"):
        values["domain"] = values["company_domain"]
    if values.get("company_name") and not values.get("company"):
        values["company"] = values["company_name"]
    allowed = PersonQuery.__dataclass_fields__
    return PersonQuery(**{key: value for key, value in values.items() if key in allowed and value})


def _content(file_path: str | None, csv_text: str | None) -> tuple[bytes, str]:
    if bool(file_path) == bool(csv_text):
        raise ValueError("Provide exactly one of file_path or csv_text")
    if csv_text:
        return csv_text.encode("utf-8"), "pasted.csv"
    path = Path(file_path).expanduser()
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("The file is larger than 64 MiB")
    return path.read_bytes(), path.name


class LocalBackend:
    """Runs the engines in this process. List jobs use PostgreSQL when configured,
    otherwise small lists run in memory."""

    def __init__(self, services) -> None:
        self.services = services
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    @property
    def tenant(self) -> str:
        return CURRENT_TENANT.get()

    def verify(self, emails: list[str], max_age_days: float | None = None) -> list[dict]:
        if len(emails) == 1 and self.services.store is not None:
            lookups = self.services.lookups()
            results = [lookups.verify(self.tenant, emails[0], max_age_days)]
        else:
            verifier = self.services.verifier(self.tenant)
            results = self._track(
                "verify",
                [{"email": email, "max_age_days": max_age_days} for email in emails],
                [r.to_dict() for r in verifier.verify_many(emails, max_age_days=max_age_days)],
            )
        if meter := self.services.usage():
            meter.add(self.tenant, "verifications", len(results))
            meter.add(self.tenant, "billable", sum(bool(r["billable"]) for r in results))
        return [summarize_verification(result) for result in results]

    def _track(self, kind: str, payloads: list[dict], results: list[dict]) -> list[dict]:
        if self.services.store is None:
            return results
        lookups = self.services.lookups()
        return [
            lookups.track(kind, self.tenant, payload, result)
            for payload, result in zip(payloads, results, strict=True)
        ]

    def find(self, people: list[dict]) -> list[dict]:
        queries = [_person(person) for person in people]
        if len(queries) == 1 and self.services.store is not None:
            results = [self.services.lookups().find(self.tenant, queries[0])]
        else:
            found = self.services.finder(self.tenant).find_many(queries)
            results = self._track(
                "find", [asdict(query) for query in queries], [r.to_dict() for r in found]
            )
        if meter := self.services.usage():
            meter.add(self.tenant, "finds_attempted", len(results))
            meter.add(self.tenant, "finds_valid", sum(r["status"] == "valid" for r in results))
            meter.add(self.tenant, "billable", sum(bool(r["billable"]) for r in results))
        return [summarize_find(result) for result in results]

    def lookup(self, request_id: str) -> dict:
        if self.services.store is None:
            raise ValueError("Without a job database every answer is already complete")
        found = self.services.lookups().get(self.tenant, request_id)
        if found is None:
            raise ValueError("Lookup not found; it was deleted or has expired")
        return _lookup_summary(found)

    def domain(self, domain: str) -> dict:
        facts = self.services.verifier(self.tenant).domain_facts(domain.strip().lower())
        payload = asdict(facts)
        payload["steps"] = [f"{s.name}: {s.outcome.value} — {s.detail}" for s in facts.steps]
        return payload

    def health(self) -> dict:
        report = self.services.health()
        return {
            "mode": self.services.mode,
            "ready": report.ready,
            "summary": report.summary,
            "checks": [asdict(check) for check in report.checks],
            "canaries": self.services.canaries().all() if self.services.store else [],
        }

    def usage(self) -> dict:
        meter = self.services.usage()
        return meter.summary(self.tenant) if meter else {"totals": {}, "note": "no database"}

    def start_job(self, content: bytes, filename: str, job_type: str, mapping: dict | None) -> dict:
        table = read_table(content, filename)
        detected = detect_mapping(table)
        chosen = Mapping.from_columns(table.columns, mapping) if mapping else detected
        if job_type == "auto":
            job_type = (
                "find_missing"
                if chosen.can_find and chosen.can_verify
                else "find"
                if chosen.can_find
                else "verify"
            )
        if job_type == "verify" and not chosen.can_verify:
            raise ValueError(f"No email column found; detected {chosen.to_dict(table.columns)}")
        if job_type != "verify" and not chosen.can_find:
            raise ValueError(
                "Finding needs a person name and a company domain/website/work email column;"
                f" detected {chosen.to_dict(table.columns)}"
            )
        if self.services.store is not None:
            from oikko_email.pipeline.store import ListStore

            lists = ListStore(self.services.store)
            created = lists.create_import(self.tenant, filename, table, chosen, content)
            job = lists.create_job(
                self.tenant, UUID(created["id"]), job_type, chosen.fields, len(table.rows), filename
            )
            return self._job_summary(job)
        if len(table.rows) > MAX_INLINE_ROWS:
            raise ValueError(f"Without a job database, lists are limited to {MAX_INLINE_ROWS} rows")
        from oikko_email.pipeline.runner import handle_chunk, list_knowledge

        recs = list(records(table, chosen))
        verifier = self.services.verifier(self.tenant)
        finder = self.services.finder(self.tenant) if job_type != "verify" else None
        pairs, shared = list_knowledge(recs) if finder else ([], set())
        results = handle_chunk(job_type, recs, verifier, finder, pairs, shared=shared)
        job_id = str(uuid4())
        job = {
            "id": job_id,
            "job_type": job_type,
            "status": "completed",
            "total": len(recs),
            "processed": len(recs),
            "percent": 100.0,
            "counts": dict(Counter(status for status, _ in results)),
            "columns": table.columns,
            "mapping": chosen.to_dict(table.columns),
            "rows": [
                {"row_no": i, "source_row": rec.source_row, "status": status, "result": result}
                for i, (rec, (status, result)) in enumerate(zip(recs, results, strict=True))
            ],
        }
        with self._lock:
            self._jobs[job_id] = job
        return self._job_summary(job)

    @staticmethod
    def _job_summary(job: dict) -> dict:
        keys = ("id", "job_type", "status", "stage", "total", "processed", "percent", "counts")
        return {key: job.get(key) for key in keys if key in job}

    def get_job(self, job_id: str) -> dict:
        with self._lock:
            if job_id in self._jobs:
                return self._job_summary(self._jobs[job_id])
        if self.services.store is None:
            raise ValueError("Job not found")
        from oikko_email.pipeline.store import ListStore

        job = ListStore(self.services.store).get_job(self.tenant, UUID(job_id))
        if job is None:
            raise ValueError("Job not found")
        return self._job_summary(job)

    def job_rows(self, job_id: str, status: str | None, offset: int, limit: int) -> dict:
        with self._lock:
            memory = self._jobs.get(job_id)
        if memory is not None:
            rows = [r for r in memory["rows"] if not status or r["status"] in status.split(",")]
            rows = rows[offset : offset + limit]
        else:
            if self.services.store is None:
                raise ValueError("Job not found")
            from oikko_email.pipeline.store import ListStore

            rows = ListStore(self.services.store).rows(
                self.tenant, UUID(job_id), status=status, offset=offset, limit=limit
            )
        return {"job_id": job_id, "offset": offset, "rows": [_row_summary(r) for r in rows]}


def _lookup_summary(found: dict) -> dict:
    summarize = summarize_find if found["kind"] == "find" else summarize_verification
    return {**found, "result": summarize(found["result"])}


def _row_summary(row: dict) -> dict:
    result = row["result"]
    summary = (
        summarize_find(result) if result.get("mode") == "find" else summarize_verification(result)
    )
    summary.pop("steps", None)
    return {"source_row": row["source_row"], "status": row["status"], **summary}


class HttpBackend:
    """Calls a hosted Oikko API with an API key (for MCP clients far from the engine)."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 120) -> None:
        self.client = httpx.Client(
            base_url=base_url.rstrip("/") + "/api/v1",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    def _call(self, method: str, path: str, **kwargs):
        response = self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text[:200]
            raise ValueError(f"Oikko API {response.status_code}: {detail}")
        return response.json() if response.content else None

    def verify(self, emails: list[str], max_age_days: float | None = None) -> list[dict]:
        one = len(emails) == 1
        query = {"email": emails[0]} if one else {"emails": emails}
        body = self._call("POST", "/verify", json={**query, "max_age_days": max_age_days})
        results = [body["result"]] if one else body["results"]
        return [summarize_verification(result) for result in results]

    def lookup(self, request_id: str) -> dict:
        return _lookup_summary(self._call("GET", f"/lookups/{request_id}"))

    def find(self, people: list[dict]) -> list[dict]:
        one = len(people) == 1
        body = self._call(
            "POST", "/find", json={"person": people[0]} if one else {"people": people}
        )
        return [summarize_find(result) for result in ([body["result"]] if one else body["results"])]

    def domain(self, domain: str) -> dict:
        return self._call("GET", f"/domains/{domain}")

    def health(self) -> dict:
        return self._call("GET", "/probe/health")

    def usage(self) -> dict:
        return self._call("GET", "/usage")

    def start_job(self, content: bytes, filename: str, job_type: str, mapping: dict | None) -> dict:
        imported = self._call("POST", "/imports", params={"filename": filename}, content=content)
        if job_type == "auto":
            modes = imported["mapping"]["modes"]
            job_type = (
                "find_missing" if {"verify", "find"} <= set(modes)
                else "find" if "find" in modes else "verify"
            )  # fmt: skip
        body = {"import_id": imported["import_id"], "job_type": job_type, "mapping": mapping}
        return self._call("POST", "/list-jobs", json=body)

    def get_job(self, job_id: str) -> dict:
        return self._call("GET", f"/list-jobs/{job_id}")

    def job_rows(self, job_id: str, status: str | None, offset: int, limit: int) -> dict:
        params = {"offset": offset, "limit": limit, **({"status": status} if status else {})}
        body = self._call("GET", f"/list-jobs/{job_id}/rows", params=params)
        body["rows"] = [_row_summary(row) for row in body["rows"]]
        return body


def content_for(file_path: str | None, csv_text: str | None) -> tuple[bytes, str]:
    return _content(file_path, csv_text)
