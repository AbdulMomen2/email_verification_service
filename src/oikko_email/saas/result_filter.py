"""Search, filters and sort shared by list rows and single lookups.

Column expressions are fixed SQL chosen by the caller; everything that comes from a
request is either a bound parameter or looked up in an allow-list.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

SOURCE_COLUMN = re.compile(r"column:(\d{1,3})")


def contains(text: str) -> str:
    """An ILIKE pattern that matches the text literally."""
    for char in "\\%_":
        text = text.replace(char, "\\" + char)
    return f"%{text.strip()}%"


@dataclass(frozen=True)
class ResultFilter:
    status: str = ""  # comma-separated, like provider and gateway
    provider: str = ""
    gateway: str = ""
    days: int | None = None  # checked within this many days
    text: str = ""

    def where(self, columns: Mapping[str, str]) -> tuple[str, list]:
        """`columns` maps status, provider, gateway, checked and text to SQL."""
        sql, params = "", []
        for name in ("status", "provider", "gateway"):
            if value := getattr(self, name):
                sql += f" AND {columns[name]} = ANY(%s)"
                params.append(value.split(","))
        if self.days:
            sql += f" AND {columns['checked']} > now() - make_interval(days => %s)"
            params.append(self.days)
        if self.text.strip():
            sql += f" AND {columns['text']} ILIKE %s"
            params.append(contains(self.text))
        return sql, params

    def facets(self, connection, source: str, params: list, columns: Mapping[str, str]) -> dict:
        """Rows per status, provider and gateway. Each count ignores its own filter, so
        the menu shows what choosing another value would give."""
        counts = {}
        for name in ("status", "provider", "gateway"):
            where, values = replace(self, **{name: ""}).where(columns)
            rows = connection.execute(
                f"SELECT {columns[name]} AS value, count(*) AS n {source}{where} GROUP BY 1",
                [*params, *values],
            ).fetchall()
            counts[name] = {row["value"]: row["n"] for row in rows}
        return counts


def status_now(status: str, address: str, tenant: str) -> str:
    """The stored status, or `do_not_mail` once the workspace has blocked the address, so
    filters and counts agree with what `mask_suppressed` shows."""
    blocked = (
        f"EXISTS (SELECT 1 FROM app_suppressions s WHERE s.tenant = {tenant} AND"
        f" ((s.scope = 'EMAIL' AND s.value = {address})"
        f" OR (s.scope = 'DOMAIN' AND s.value = split_part({address}, '@', 2))))"
    )
    return f"CASE WHEN {blocked} THEN 'do_not_mail' ELSE {status} END"


NO_FILTER = ResultFilter()


def order_by(sort: str, keys: Mapping[str, str], source: str | None = None) -> tuple[str, list]:
    """`confidence` ascending, `-confidence` descending, `column:2` a source column.

    Raises ValueError for anything else."""
    direction = "DESC" if sort.startswith("-") else "ASC"
    name = sort.removeprefix("-")
    if name in keys:
        return f"{keys[name]} {direction} NULLS LAST", []
    if source and (match := SOURCE_COLUMN.fullmatch(name)):
        return f"lower(nullif({source}->>%s::int, '')) {direction} NULLS LAST", [int(match[1])]
    raise ValueError(f"Unknown sort: {name[:40]}")
