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


async def partial_file(
    key: str, filename: str, size: int, start: int, end: int
) -> StreamingResponse:
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    store = await asyncio.to_thread(storage.client)
    result = await asyncio.to_thread(
        store.get_object, Bucket=storage.bucket(), Key=key, Range=f"bytes={start}-{end}"
    )
    body = result["Body"]
    length = end - start + 1
    content_range = f"bytes {start}-{end}/{size}"
    if result.get("ContentRange") != content_range or result.get("ContentLength") != length:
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
            "Content-Range": content_range,
            "Content-Length": str(length),
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
            "X-Content-Type-Options": "nosniff",
        }
    )
    if result.get("ETag"):
        headers["ETag"] = result["ETag"]
    return StreamingResponse(
        chunks(), status_code=206, media_type="application/octet-stream", headers=headers
    )
