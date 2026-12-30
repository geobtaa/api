import hashlib
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image

from app.assets import storage
from app.domain import DomainError


class ObjectStore:
    def __init__(self, body):
        self.body = body
        self.promoted = {}

    def get_object(self, **params):
        return {"Body": BytesIO(self.body)}

    def upload_file(self, path, bucket, key, ExtraArgs):
        self.promoted[key] = (Path(path).read_bytes(), ExtraArgs["ContentType"])


@pytest.fixture
def upload(monkeypatch):
    image = BytesIO()
    Image.new("RGB", (10, 5)).save(image, format="PNG")
    store = ObjectStore(image.getvalue())
    monkeypatch.setenv("ASSET_CLAMD_HOST", "test-scanner")
    monkeypatch.setenv("ASSET_BUCKET", "test-bucket")
    monkeypatch.setenv("ASSET_MEDIA_TYPES", "image/png")
    monkeypatch.setenv("ASSET_MAX_BYTES", "1024")
    monkeypatch.setattr(storage, "client", lambda: store)
    monkeypatch.setattr(storage, "scan_stream", lambda *_: b"stream: OK")
    return store, dict(
        storage_prefix="",
        file_key=uuid4(),
        byte_count=len(store.body),
        sha256=hashlib.sha256(store.body).hexdigest(),
    )


@pytest.mark.parametrize("prefix", ["", "geomg/testing"])
def test_retry_after_promotion_reuses_verified_objects(upload, prefix):
    store, data = upload
    data["storage_prefix"] = prefix
    result = storage.promote(data)
    assert storage.promote(data) == result
    assert (result["width"], result["height"]) == (10, 5)
    root = prefix + "/" if prefix else ""
    assert result["object_key"] == f"{root}originals/{data['file_key']}/{data['sha256']}"
    assert result["preview_key"] == f"{root}previews/{data['file_key']}/{data['sha256']}.png"
    assert len(store.promoted) == 2
    assert store.promoted[result["object_key"]] == (store.body, "image/png")
    assert store.promoted[result["preview_key"]][1] == "image/png"


@pytest.mark.parametrize(
    "failure",
    ["checksum_mismatch", "invalid_size", "scan_rejected", "scan_unavailable"],
)
def test_rejected_upload_never_promoted(upload, monkeypatch, failure):
    store, data = upload
    if failure == "checksum_mismatch":
        data["sha256"] = "0" * 64
    elif failure == "invalid_size":
        data["byte_count"] -= 1
    else:
        reply = b"stream: Test FOUND" if failure == "scan_rejected" else b"stream: limit ERROR"
        monkeypatch.setattr(storage, "scan_stream", lambda *_: reply)
    with pytest.raises(DomainError) as exc:
        storage.promote(data)
    assert exc.value.code == failure
    assert not store.promoted


@pytest.mark.parametrize(
    "filename, detected, expected",
    [
        ("index.pmtiles", "application/octet-stream", "application/vnd.pmtiles"),
        ("data.gpkg", "application/geopackage+sqlite3", "application/geopackage+sqlite3"),
        ("record.xml", "text/html", "application/xml"),
        ("points.laz", "application/octet-stream", "application/octet-stream"),
        ("survey.nc", "application/x-netcdf", "application/x-netcdf"),
        ("archive.zip", "application/zip", "application/zip"),
        ("custom.data", "application/x-unknown", "application/x-unknown"),
        ("report.html", "text/html", "text/html"),
    ],
)
def test_verification_is_format_independent(upload, monkeypatch, filename, detected, expected):
    store, data = upload
    store.body = {
        "index.pmtiles": b"PMTiles\x03",
        "record.xml": b"<?xml version='1.0'?><metadata/>",
    }.get(filename, b"data")
    monkeypatch.setattr(storage.subprocess, "check_output", lambda *a, **k: detected)
    data.update(
        filename=filename, byte_count=len(store.body), sha256=hashlib.sha256(store.body).hexdigest()
    )
    result = storage.promote(data)
    assert store.promoted[result["object_key"]] == (store.body, expected)
    assert result["preview_key"] is None


@pytest.mark.parametrize(
    "failure", ["too_many_pixels", "decoder_limit", "unsupported_raster", "preview_store"]
)
def test_preview_failures_keep_original(upload, monkeypatch, failure):
    store, data = upload
    if failure == "too_many_pixels":

        class LargeRaster:
            size = (9000, 6000)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        monkeypatch.setattr(Image, "open", lambda *a, **k: LargeRaster())
    elif failure == "preview_store":
        send = store.upload_file

        def fail_preview(path, bucket, key, ExtraArgs):
            if key.startswith("previews/"):
                raise OSError("preview unavailable")
            send(path, bucket, key, ExtraArgs)

        monkeypatch.setattr(store, "upload_file", fail_preview)
    else:

        def unsupported(*args, **kwargs):
            raise Image.DecompressionBombError if failure == "decoder_limit" else OSError

        monkeypatch.setattr(Image, "open", unsupported)
    result = storage.promote(data)
    assert result["preview_key"] is None
    assert store.promoted == {result["object_key"]: (store.body, "image/png")}
    if failure == "too_many_pixels":
        assert (result["width"], result["height"]) == (9000, 6000)


def test_media_probe_is_optional_but_actual_byte_limit_is_enforced(upload, monkeypatch):
    store, data = upload

    def unsupported(*a, **k):
        raise OSError

    monkeypatch.setattr(storage.subprocess, "check_output", unsupported)
    monkeypatch.setenv("ASSET_MAX_BYTES", str(len(store.body) - 1))
    with pytest.raises(DomainError, match="exceeds"):
        storage.promote(data)
    assert not store.promoted
    monkeypatch.setenv("ASSET_MAX_BYTES", str(len(store.body)))
    assert storage.promote(data)["media_type"] == "application/octet-stream"
