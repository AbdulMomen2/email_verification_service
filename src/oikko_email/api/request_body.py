"""Bound request bodies and reduce CSVs to logical email rows."""

import asyncio
import csv
from collections.abc import Iterator
from io import StringIO

from fastapi import HTTPException, Request
from starlette.requests import ClientDisconnect


def require_csv(request: Request) -> None:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "text/csv":
        raise HTTPException(415, "Send the CSV as a text/csv request body")


async def read_bounded_body(request: Request, maximum: int, timeout: float = 60) -> bytearray:
    content = bytearray()
    try:
        async with asyncio.timeout(timeout):
            async for chunk in request.stream():
                if len(content) + len(chunk) > maximum:
                    raise HTTPException(413, "Request body exceeds the size limit")
                content.extend(chunk)
    except TimeoutError:
        raise HTTPException(408, "Request body deadline expired") from None
    except ClientDisconnect:
        raise HTTPException(400, "Request body interrupted") from None
    return content


def email_rows(content: bytearray, column: str, maximum: int) -> Iterator[str]:
    try:
        reader = csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, [])
        if header.count(column) != 1:
            raise ValueError("Email column must occur exactly once")
        index = header.index(column)
        number = 0
        for number, row in enumerate(reader, 1):
            if number > maximum:
                raise ValueError(f"Input exceeds {maximum:,} data rows")
            yield row[index] if index < len(row) else ""
        if number == 0:
            raise ValueError("Input has no email rows")
    except (UnicodeError, csv.Error):
        raise ValueError("Upload must be valid UTF-8 CSV") from None
