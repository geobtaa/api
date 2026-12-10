"""Immutable S3 objects for generated public thumbnails and map renditions."""

import asyncio
import base64
import hashlib
import os
import re
from functools import lru_cache, wraps

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi.responses import RedirectResponse


def enabled():
    return os.getenv("VISUAL_ASSET_DURABLE_STORE", "database").lower() == "s3"


def bucket():
    name = os.getenv("VISUAL_ASSET_BUCKET") or os.getenv("ASSET_BUCKET")
    if not name:
        raise RuntimeError("Configure the visual asset bucket before enabling S3")
    return name


@lru_cache(maxsize=2)
def client(browser=False):
    endpoint = (os.getenv("VISUAL_ASSET_S3_BROWSER_ENDPOINT") if browser else None) or os.getenv(
        "VISUAL_ASSET_S3_ENDPOINT"
    )
    return boto3.client(
        "s3", endpoint_url=endpoint or None, config=Config(signature_version="s3v4")
    )


def put(body, media, *, pending=False):
    if not body or not media.startswith("image/"):
        raise ValueError("Visual storage requires image bytes and a media type")
    digest = hashlib.sha256(body)
    prefix = "visuals/pending" if pending else "visuals"
    key = f"{prefix}/{digest.hexdigest()[:2]}/{digest.hexdigest()}"
    try:
        client().put_object(
            Bucket=bucket(),
            Key=key,
            Body=body,
            ContentType=media,
            CacheControl="public, max-age=31536000, immutable",
            ContentDisposition="inline",
            ChecksumSHA256=base64.b64encode(digest.digest()).decode(),
            IfNoneMatch="*",
        )
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
        head = client().head_object(Bucket=bucket(), Key=key, ChecksumMode="ENABLED")
        checksum = head.get("ChecksumSHA256")
        valid = head["ContentLength"] == len(body) and head["ContentType"] == media
        if checksum:
            valid = valid and checksum == base64.b64encode(digest.digest()).decode()
        else:
            valid = valid and get(key) == (body, media)
        if not valid:
            raise ValueError("Existing visual object failed integrity verification") from exc
    return key


def get(key):
    response = client().get_object(Bucket=bucket(), Key=key)
    with response["Body"] as stream:
        return stream.read(), response["ContentType"]


def location(key):
    match = re.fullmatch(r"visuals/(?:pending/)?([0-9a-f]{2})/([0-9a-f]{64})", key)
    if not match or not match[2].startswith(match[1]):
        raise ValueError("Invalid public visual object key")
    origin = os.getenv("VISUAL_ASSET_PUBLIC_BASE", "").rstrip("/")
    return (
        f"{origin}/{key}"
        if origin
        else client(browser=True).generate_presigned_url(
            "get_object", Params={"Bucket": bucket(), "Key": key}, ExpiresIn=900
        )
    )


def redirect(key):
    # An alias may change and a presigned URL expires. Cache the bytes at S3.
    return RedirectResponse(location(key), status_code=302, headers={"Cache-Control": "no-store"})


def deliver_image(handler):
    """Delegate successful image bodies, including first renders, to object storage."""

    @wraps(handler)
    async def wrapped(*args, **kwargs):
        response = await handler(*args, **kwargs)
        media = response.media_type or ""
        if enabled() and response.status_code == 200 and media.startswith("image/"):
            pending = response.headers.get("X-Thumbnail-Pending") == "true"
            key = await asyncio.to_thread(put, bytes(response.body), media, pending=pending)
            return redirect(key)
        return response

    return wrapped
