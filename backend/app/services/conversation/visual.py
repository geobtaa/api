"""Optional local CLIP index for public map thumbnails. No remote image fetching."""

import asyncio
import hashlib
import io
import os
import sqlite3
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path

import httpx
import numpy as np
from PIL import Image, ImageOps
from sqlalchemy import select

from app.services.conversation.catalog import public_rows
from db.models import generated_visual_asset_links as links
from db.models import generated_visual_assets as assets
from db.models import resource_thumbnail_state as state
from db.models import resources
from db.session import sync_engine

# Xenova/clip-vit-base-patch32, pinned quantized ONNX projections.
REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"
CHECKSUMS = {
    "onnx/vision_model_quantized.onnx": "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",  # noqa: E501
    "onnx/text_model_quantized.onnx": "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a",  # noqa: E501
    "tokenizer.json": "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd",
}


def directory():
    return Path(os.environ["CONVERSATION_VISUAL_DIR"]).resolve()


def index_path():
    return directory() / f"maps-{REVISION}-v1.sqlite"


@lru_cache
def checked(name):
    path = directory() / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != CHECKSUMS[name]:
        raise ValueError("Unexpected CLIP model revision")
    return str(path)


@lru_cache
def encoder(kind):
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    return ort.InferenceSession(
        checked(f"onnx/{kind}_model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
    )


def normalize(vectors):
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms == 0).any():
        raise ValueError("Invalid CLIP vector")
    return vectors / norms


def pixels(body):
    with Image.open(io.BytesIO(body), formats=["JPEG", "PNG"]) as im:
        if min(im.size) < 96 or max(im.size) > 2048:
            return None
        # Preserve borders, cartouches and legends at the edges of the map.
        rgb = ImageOps.pad(
            im.convert("RGB"), (224, 224), Image.Resampling.BICUBIC, color=(240, 240, 240)
        )
        if rgb.convert("L").entropy() < 2:
            return None
        image = np.asarray(rgb, dtype=np.float32) / 255
        image -= np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
        image /= np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
        return image.transpose(2, 0, 1)


def thumbnails():
    """Select one local thumbnail link per published, public map with a successful preview."""
    return (
        select(links.c.resource_id, links.c.asset_hash, links.c.updated_at)
        .select_from(
            links.join(resources, resources.c.id == links.c.resource_id)
            .join(state, state.c.resource_id == links.c.resource_id)
            .join(assets, assets.c.asset_hash == links.c.asset_hash)
        )
        .where(
            *public_rows(),
            resources.c.dct_accessRights_s == "Public",
            resources.c.gbl_resourceClass_sm.any("Maps"),
            state.c.state == "success",
            assets.c.asset_kind == "thumbnail",
            links.c.asset_kind == "thumbnail",
            assets.c.content_type.in_(["image/png", "image/jpeg"]),
            assets.c.body.is_not(None),
            assets.c.byte_size.between(4096, 2097152),
        )
        .distinct(links.c.resource_id)
        .order_by(links.c.resource_id, links.c.updated_at.desc(), links.c.id.desc())
    )


def bodies(keys):
    with sync_engine.connect() as db:
        rows = db.execute(
            select(assets.c.asset_hash, assets.c.body).where(
                assets.c.asset_hash.in_(keys),
                assets.c.asset_kind == "thumbnail",
                assets.c.byte_size.between(4096, 2097152),
            )
        )
        return {key: bytes(body) for key, body in rows if body}


def build(limit, apply):
    with sync_engine.connect() as db:
        rows = db.execute(thumbnails()).all()
    # Legacy cache identifiers can be URL hashes. Keep a separate digest of the bytes.
    live = {rid: (key, str(stamp)) for rid, key, stamp in rows}
    print(f"{len(live)} public maps with local preview links", flush=True)
    if not apply:
        return
    index_path().touch(mode=0o600, exist_ok=True)
    with sqlite3.connect(index_path()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS previews(
            id TEXT PRIMARY KEY, asset TEXT, stamp TEXT, digest TEXT, vector BLOB)""")
        # A small incremental job must make progress even if the first batch
        # contains only low-information thumbnails.
        conn.execute("""CREATE TABLE IF NOT EXISTS skipped(
            id TEXT PRIMARY KEY, asset TEXT, stamp TEXT)""")
        previous = {
            rid: (key, stamp)
            for rid, key, stamp in conn.execute(
                "SELECT id,asset,stamp FROM skipped UNION ALL SELECT id,asset,stamp FROM previews"
            )
        }
        outdated = [(rid,) for rid, old in previous.items() if live.get(rid) != old]
        conn.executemany("DELETE FROM previews WHERE id=?", outdated)
        conn.executemany("DELETE FROM skipped WHERE id=?", outdated)
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='captions'"
        ).fetchone():
            conn.execute("DELETE FROM captions WHERE digest NOT IN (SELECT digest FROM previews)")
        conn.commit()
        pending = [rid for rid in live if previous.get(rid) != live[rid]]
        pending.sort(key=lambda rid: hashlib.sha256(rid.encode()).digest())
        print(f"{len(pending)} new or changed, {len(outdated)} removed", flush=True)
        pending = pending[:limit]
        for start in range(0, len(pending), 64):
            batch = pending[start : start + 64]
            images = bodies([live[rid][0] for rid in batch])
            values = []
            skipped = []
            for rid in batch:
                key, stamp = live[rid]
                body = images.get(key)
                if not body:
                    continue
                try:
                    image = pixels(body)
                except (ValueError, OSError, Image.DecompressionBombError):
                    image = None
                if image is None:
                    skipped.append((rid, key, stamp))
                else:
                    values.append((rid, key, stamp, hashlib.sha256(body).hexdigest(), image))
            conn.executemany("INSERT OR REPLACE INTO skipped VALUES (?,?,?)", skipped)
            conn.commit()
            for i in range(0, len(values), 8):
                chunk = values[i : i + 8]
                inputs = np.stack([v[-1] for v in chunk])
                vectors = normalize(encoder("vision").run(None, {"pixel_values": inputs})[0])
                conn.executemany(
                    "INSERT OR REPLACE INTO previews VALUES(?,?,?,?,?)",
                    [(*v[:-1], vec.tobytes()) for v, vec in zip(chunk, vectors, strict=True)],
                )
            conn.commit()
            if start % 512 == 0 or start + 64 >= len(pending):
                print(f"Processed {start + len(batch)}/{len(pending)}", flush=True)


@lru_cache
def tokenizer():
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(checked("tokenizer.json"))
    tok.enable_truncation(max_length=77)
    return tok


def text_vector(phrase):
    ids = tokenizer().encode(phrase).ids
    return normalize(encoder("text").run(None, {"input_ids": np.array([ids], dtype=np.int64)})[0])[
        0
    ]


def read_index():
    with sqlite3.connect(index_path().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("SELECT id,asset,stamp,digest,vector FROM previews").fetchall()
    if not rows:
        return [], np.empty((0, 512), dtype=np.float32)
    return [r[:4] for r in rows], np.stack([np.frombuffer(r[4], dtype=np.float32) for r in rows])


def clean_preview(data):
    """Strip embedded metadata and bound the thumbnail before delivery or captioning."""
    import base64

    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as image:
        if max(image.size) > 2048:
            raise ValueError("Oversized image")
        image.thumbnail((640, 640))
        jpeg = io.BytesIO()
        image.convert("RGB").save(jpeg, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(jpeg.getvalue()).decode()


def current_images(rows):
    """Verify publication, current resource link and actual content again at use time."""
    if not rows:
        return {}
    with sync_engine.connect() as db:
        current = {
            rid: (key, str(stamp))
            for rid, key, stamp in db.execute(
                thumbnails().where(links.c.resource_id.in_([row[0] for row in rows]))
            )
        }
    allowed = [
        (rid, key, digest) for rid, key, stamp, digest in rows if current.get(rid) == (key, stamp)
    ]
    images = bodies([key for _, key, _ in allowed])
    return {
        rid: images[key]
        for rid, key, digest in allowed
        if key in images and hashlib.sha256(images[key]).hexdigest() == digest
    }


def captions():
    from .visual_descriptions import VERSION

    with sqlite3.connect(index_path().as_uri() + "?mode=ro", uri=True) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='captions'"
        ).fetchone():
            return {}
        return {
            key: (desc, np.frombuffer(blob, dtype=np.float32) if blob else None)
            for key, desc, blob in db.execute(
                "SELECT digest,caption,embedding FROM captions WHERE version=?", (VERSION,)
            )
        }


def ranked_candidates(query, descriptions, query_embedding):
    rows, matrix = read_index()
    if not rows:
        return []
    # A generic map is visually close to almost every query in this collection.
    # Discount that direction to surface the requested motifs.
    target = text_vector(query)
    baseline = text_vector("a scan of a historical paper map")
    direct = matrix @ target
    scores = matrix @ (target - 0.55 * baseline)
    # Caption and image vectors have different coordinate systems. Rank separately.
    semantic = {}
    if query_embedding is not None:
        for digest, (_, vec) in descriptions.items():
            if vec is not None:
                semantic[digest] = float(vec @ query_embedding)
    image_order = np.argsort(-scores)
    caption_order = sorted(semantic, key=semantic.get, reverse=True)
    # Keep both retrieval paths represented, even in a small caption pilot.
    shortlist = [rows[i] for i in image_order if direct[i] >= 0.20]
    lookup = {row[3]: row for row in rows}
    by_caption = [lookup[d] for d in caption_order if d in lookup and semantic[d] >= 0.54]
    ordered = []
    seen = set()
    for pair in zip_longest(by_caption, shortlist):
        ordered.extend(row for row in pair if row is not None)
    result = []
    for row in ordered:
        if row[0] not in seen and descriptions.get(row[3], (True,))[0]:
            result.append(row)
            seen.add(row[0])
    return result


def preview_rows(ids):
    with sqlite3.connect(index_path().as_uri() + "?mode=ro", uri=True) as db:
        rows = []
        for rid in dict.fromkeys(ids):
            row = db.execute(
                "SELECT id,asset,stamp,digest FROM previews WHERE id=?", (rid,)
            ).fetchone()
            if row:
                rows.append(row)
        return rows


async def revisit(ids, scope):
    """Reload the displayed cards in order after rechecking the current filters."""
    from . import catalog

    if not index_path().exists():
        return []
    allowed = set(await catalog.eligible_ids(scope, ids))
    rows = await asyncio.to_thread(preview_rows, [rid for rid in ids if rid in allowed])
    if not rows:
        return []
    descriptions = await asyncio.to_thread(captions)
    return await cards([r for r in rows if descriptions.get(r[3], (True,))[0]], descriptions)


async def suggestions(query, scope, provider):
    from . import catalog
    from .provider import Unavailable

    if not index_path().exists():
        return []
    descriptions = await asyncio.to_thread(captions)
    vector = None
    if descriptions:
        try:
            vector = (await provider.embed([query]))[0]
        except (Unavailable, TimeoutError, httpx.HTTPError):
            pass
    rows = await asyncio.to_thread(ranked_candidates, query, descriptions, vector)
    visible = []
    # Eligibility comes from the actual catalog query, including the theme's filters.
    # Scan further when a map area or date facet eliminates the nearest neighbors.
    for start in range(0, len(rows), 4000):
        batch = rows[start : start + 4000]
        allowed = set(await catalog.eligible_ids(scope, [r[0] for r in batch]))
        visible.extend(r for r in batch if r[0] in allowed)
        if len(visible) >= 16:
            break
    if not visible:
        return []
    return await cards(visible[:16], descriptions)


async def cards(shortlist, descriptions):
    from urllib.parse import quote

    from . import catalog
    from .service import VisualMatch

    records = await catalog.evidence([r[0] for r in shortlist])
    images = await asyncio.to_thread(current_images, shortlist)
    seen = set()
    results = []
    for rid, _, _, digest in shortlist:
        if digest in seen or rid not in records or rid not in images or rid in {".", ".."}:
            continue
        record = records[rid]
        seen.add(digest)
        results.append(
            VisualMatch(
                id=rid,
                title=record["dct_title_s"],
                url="/resources/" + quote(rid, safe=""),
                period=record.get("dct_temporal_sm") or record.get("gbl_indexYear_im", ""),
                preview=clean_preview(images[rid]),
                description=descriptions.get(digest, ("",))[0],
            )
        )
        if len(results) == 14:
            break
    return results
