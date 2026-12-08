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
    ["checksum_mismatch", "invalid_size", "scan_rejected", "scan_unavailable", "invalid_media"],
)
def test_rejected_upload_never_promoted(upload, monkeypatch, failure):
    store, data = upload
    if failure == "checksum_mismatch":
        data["sha256"] = "0" * 64
    elif failure == "invalid_size":
        data["byte_count"] -= 1
    elif failure == "invalid_media":
        monkeypatch.setenv("ASSET_MEDIA_TYPES", "text/plain")
    else:
        reply = b"stream: Test FOUND" if failure == "scan_rejected" else b"stream: limit ERROR"
        monkeypatch.setattr(storage, "scan_stream", lambda *_: reply)
    with pytest.raises(DomainError) as exc:
        storage.promote(data)
    assert exc.value.code == failure
    assert not store.promoted
