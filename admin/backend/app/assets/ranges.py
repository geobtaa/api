"""Single-range reads for published archives, without a cross-origin redirect."""

import asyncio
import re
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from app.assets import storage
from app.domain import DomainError


def byte_range(header: str, size: int) -> tuple[int, int]:
    invalid = HTTPException(
        status_code=416,
        detail="Request a single byte range within the file",
        headers={
            "Content-Range": f"bytes */{size}",
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
        },
    )
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header.strip(), re.IGNORECASE)
    if not match or not size:
        raise invalid
    left, right = match.groups()
    try:
        if not left:
            start, end = max(0, size - int(right)), size - 1
        else:
            start = int(left)
            end = min(int(right), size - 1) if right else size - 1
    except ValueError:
        raise invalid from None
    if start > end:
        raise invalid
    return start, end


async def stream_file(
    key: str, filename: str, size: int, interval: tuple[int, int] | None = None
) -> StreamingResponse:
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    store = await asyncio.to_thread(storage.client)
    params = {}
    length = size
    if interval is not None:
        start, end = interval
        params["Range"] = f"bytes={start}-{end}"
        length = end - start + 1
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    result = await asyncio.to_thread(store.get_object, Bucket=storage.bucket(), Key=key, **params)
    body = result["Body"]
    if (
        result.get("ContentRange") != headers.get("Content-Range")
        or result.get("ContentLength") != length
    ):
        body.close()
        raise DomainError(502, "invalid_range_response", "Storage returned an unexpected range")

    async def chunks():
        try:
            while chunk := await asyncio.to_thread(body.read, 64 * 1024):
                yield chunk
        finally:
            body.close()

    headers.update(
        {
            "Content-Length": str(length),
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
            "X-Content-Type-Options": "nosniff",
        }
    )
    if result.get("ETag"):
        headers["ETag"] = result["ETag"]
    return StreamingResponse(
        chunks(),
        status_code=206 if interval is not None else 200,
        media_type="application/octet-stream",
        headers=headers,
    )
