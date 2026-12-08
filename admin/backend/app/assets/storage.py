"""Private object staging and deterministic promotion of verified originals."""

import hashlib
import os
import socket
import struct
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from PIL import Image, ImageOps, UnidentifiedImageError

from app.domain import DomainError


@lru_cache(maxsize=2)
def client(browser=False):
    endpoint = (os.getenv("ASSET_S3_BROWSER_ENDPOINT") if browser else None) or os.getenv(
        "ASSET_S3_ENDPOINT"
    )
    return boto3.client(
        "s3", endpoint_url=endpoint or None, config=Config(signature_version="s3v4")
    )


def bucket():
    name = os.getenv("ASSET_BUCKET")
    if not name:
        raise DomainError(503, "storage_unavailable", "Asset storage is not configured")
    return name


def limit():
    return min(int(os.getenv("ASSET_MAX_BYTES", "0")), 5 * 1024**3)


def configured_prefix():
    value = os.getenv("ASSET_S3_PREFIX", "").strip("/")
    if value and any(part in ("", ".", "..") for part in value.split("/")):
        raise DomainError(503, "invalid_storage_prefix", "Asset storage prefix is invalid")
    return value


def object_key(prefix, path):
    return f"{prefix}/{path}" if prefix else path


def staging(prefix, key):
    return object_key(prefix, f"staging/{key}")


def original(prefix, key, checksum):
    return object_key(prefix, f"originals/{key}/{checksum}")


def preview_key(prefix, key, checksum):
    return object_key(prefix, f"previews/{key}/{checksum}.png")


def upload_form(key, size, prefix):
    return client(browser=True).generate_presigned_post(
        Bucket=bucket(),
        Key=staging(prefix, key),
        Conditions=[["content-length-range", size, size]],
        ExpiresIn=900,
    )


def scan(path):
    host = os.getenv("ASSET_CLAMD_HOST")
    if not host:
        raise DomainError(503, "scan_unavailable", "Asset scanning is unavailable")
    try:
        reply = scan_stream(path, host)
    except OSError as exc:
        raise DomainError(503, "scan_unavailable", "Asset scanner unavailable") from exc
    if reply.endswith(b" FOUND"):
        raise DomainError(422, "scan_rejected", "File failed malware inspection")
    if reply != b"stream: OK":
        raise DomainError(503, "scan_unavailable", "Scanner could not verify this file")


def scan_stream(path, host):
    with socket.create_connection((host, int(os.getenv("ASSET_CLAMD_PORT", "3310"))), 30) as sock:
        sock.settimeout(int(os.getenv("ASSET_SCAN_TIMEOUT_SECONDS", "180")))
        sock.sendall(b"zINSTREAM\0")
        with path.open("rb") as source:
            while chunk := source.read(65536):
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
        sock.sendall(bytes(4))
        with sock.makefile("rb") as result:
            return result.read(4096).rstrip(b"\0\r\n")


def promote(upload):
    key, size = upload["file_key"], upload["byte_count"]
    prefix = upload["storage_prefix"]
    dest = original(prefix, key, upload["sha256"])
    store = client()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "original"
        try:
            obj = store.get_object(Bucket=bucket(), Key=staging(prefix, key))
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                raise DomainError(
                    409, "incomplete_upload", "Upload the file before completing it"
                ) from exc
            raise
        digest = hashlib.sha256()
        count = 0
        with obj["Body"] as stream, path.open("wb") as out:
            while chunk := stream.read(1024 * 1024):
                count += len(chunk)
                if count > min(size, limit()):
                    raise DomainError(
                        422, "invalid_size", "Uploaded file exceeds the approved size"
                    )
                digest.update(chunk)
                out.write(chunk)
        if count != size or digest.hexdigest() != upload["sha256"]:
            raise DomainError(
                422, "checksum_mismatch", "Uploaded bytes differ from the selected file"
            )
        scan(path)
        media = subprocess.check_output(
            ["file", "--brief", "--mime-type", str(path)], text=True
        ).strip()
        if media not in {v.strip() for v in os.environ.get("ASSET_MEDIA_TYPES", "").split(",")}:
            raise DomainError(422, "invalid_media", f"File type is not approved: {media}")
        preview = None
        width = height = None
        if media in {"image/jpeg", "image/png", "image/tiff", "image/webp", "image/gif"}:
            try:
                image = Image.open(path)
            except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
                raise DomainError(
                    422, "invalid_image", "Image could not be decoded safely"
                ) from exc
            with image as img:
                width, height = img.size
                if width * height > 40_000_000:
                    raise DomainError(422, "image_size", "Image exceeds preview processing limit")
                img.thumbnail((512, 512))
                thumb = Path(directory) / "preview.png"
                ImageOps.exif_transpose(img).convert("RGBA").save(thumb)
            preview = preview_key(prefix, key, upload["sha256"])
            store.upload_file(
                str(thumb),
                bucket(),
                preview,
                ExtraArgs={"ContentType": "image/png", "ChecksumAlgorithm": "SHA256"},
            )
        store.upload_file(
            str(path),
            bucket(),
            dest,
            ExtraArgs={"ContentType": media, "ChecksumAlgorithm": "SHA256"},
        )
        return dict(
            object_key=dest, preview_key=preview, width=width, height=height, media_type=media
        )


def signed_url(key, preview=False, filename=None):
    disposition = "inline" if preview else "attachment"
    if filename and not preview:
        disposition += "; filename*=UTF-8''" + quote(filename, safe="")
    return client(browser=True).generate_presigned_url(
        "get_object",
        Params={
            "Bucket": bucket(),
            "Key": key,
            "ResponseContentDisposition": disposition,
        },
        ExpiresIn=60,
    )
