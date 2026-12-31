"""Incremental public evidence index. All text vectors and OCR are local."""

import asyncio
import hashlib
import io
import json
import os
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image
from sqlalchemy import func, select

from app.elasticsearch.client import es
from db.models import resource_distributions as distributions
from db.models import resources as r
from db.session import sync_engine

from . import assets, catalog, dictionary, previews

INDEX = os.getenv("ELASTICSEARCH_INDEX", "btaa_geospatial_api") + "-research-v2"
MODEL = "Xenova/all-MiniLM-L6-v2"
REV = "751bff37182d3f1213fa05d7196b954e230abad9"
CHECKS = {
    "model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}
MAPPING = {
    "dynamic": "strict",
    "properties": {
        **{
            k: {"type": "keyword"}
            for k in ("parent", "kind", "digest", "locator", "version", "revision")
        },
        "created": {"type": "date"},
        "confidence": {"type": "float"},
        "text": {"type": "text"},
        "vector": {"type": "dense_vector", "dims": 384, "index": True, "similarity": "cosine"},
    },
}
FIELDS = [
    "id",
    "dct_title_s",
    "dct_description_sm",
    "dct_subject_sm",
    "dcat_keyword_sm",
    "gbl_resourceType_sm",
    "dct_spatial_sm",
    "gbl_indexYear_im",
    "schema_provider_s",
    "gbl_resourceClass_sm",
]


def digest(value):
    return hashlib.sha256(
        value
        if isinstance(value, bytes)
        else json.dumps(value, default=str, sort_keys=True).encode()
    ).hexdigest()


@lru_cache(maxsize=1)
def encoder():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    root = Path(os.environ["CONVERSATION_MODEL_DIR"])
    for name, checksum in CHECKS.items():
        if digest((root / name).read_bytes()) != checksum:
            raise ValueError("Unexpected sentence model revision")
    tokens = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokens.enable_truncation(max_length=256)
    tokens.enable_padding()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    ort.disable_telemetry_events()
    return tokens, ort.InferenceSession(
        str(root / "model_quantized.onnx"), opts, providers=["CPUExecutionProvider"]
    )


def vectors(texts):
    import numpy as np

    tokenizer, session = encoder()
    rows = tokenizer.encode_batch(texts)
    ids = np.array([v.ids for v in rows], dtype=np.int64)
    mask = np.array([v.attention_mask for v in rows], dtype=np.int64)
    tokens = session.run(
        None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
    )[0]
    pooled = (tokens * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1)[:, None]
    return (pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-8)).tolist()


def public():
    return [
        *catalog.public_rows(),
        r.c.dct_accessRights_s == "Public",
        r.c.dct_title_s.is_not(None),
    ]


def sample(kind, limit):
    # Round robin across providers, regions, periods, genres and sparse records.
    group = [
        r.c.schema_provider_s,
        r.c.dct_spatial_sm[1],
        r.c.gbl_indexYear_im[1] / 50,
        r.c.gbl_resourceType_sm[1],
        r.c.dct_description_sm.is_(None),
    ]
    group[2] = func.floor(group[2])
    order = func.md5(r.c.id)
    rank = func.row_number().over(partition_by=group, order_by=order)
    stmt = select(r.c.id).where(*public(), r.c.gbl_resourceClass_sm.any(kind))
    if kind == "Maps":
        stmt = stmt.where(
            r.c.id.in_(
                select(previews.state.c.resource_id).where(previews.state.c.state == "success")
            )
        )
    else:
        has_fields = (
            select(dictionary.dictionaries.c.id)
            .where(dictionary.dictionaries.c.resource_id == r.c.id)
            .exists()
        )
        stmt = stmt.order_by(has_fields.desc())
    with sync_engine.connect() as db:
        return db.execute(stmt.order_by(rank, order).limit(limit)).scalars().all()


def inputs(ids):
    """Recompute the source revision at query time, never trusting stored visibility."""
    data = {}
    with sync_engine.connect() as db:
        for row in db.execute(
            select(*(r.c[k] for k in FIELDS)).where(*public(), r.c.id.in_(ids))
        ).mappings():
            data[row.id] = {"meta": dict(row), "fields": [], "links": []}
        if not data:
            return data
        keys = list(data)
        d, e = dictionary.dictionaries.c, dictionary.entries.c
        stmt = (
            select(d.resource_id, e.id, e.field_name, e.definition)
            .join_from(
                dictionary.dictionaries, dictionary.entries, d.id == e.resource_data_dictionary_id
            )
            .where(d.resource_id.in_(keys), e.definition.is_not(None))
            .order_by(e.id)
        )
        for rid, num, name, definition in db.execute(stmt):
            if definition:
                data[rid]["fields"].append((num, name, definition[:1800]))
        for rid, key, stamp in db.execute(
            previews.public_thumbnails().where(previews.links.c.resource_id.in_(keys))
        ):
            data[rid]["image"] = (key, str(stamp))
        dist = distributions.c
        permitted = {}
        for rid, num, url, stamp, kind in db.execute(
            select(dist.resource_id, dist.id, dist.url, dist.updated_at, dist.distribution_type_id)
            .where(dist.resource_id.in_(keys))
            .order_by(dist.id)
        ):
            permitted[str(num)] = kind
            data[rid]["links"].append((num, url, str(stamp)))
    kinds = {"documentation": {6, 7}, "iiif": {11, 12}, "image": {13}}
    entries = {
        num: entry
        for num, entry in assets.manifest().items()
        if permitted.get(num) in kinds.get(entry.get("kind"), set())
    }
    for item in data.values():
        if staged := assets.approved(item["links"], entries):
            item["assets"] = staged
        item["revision"] = digest([REV, item, os.getenv("RESEARCH_ASSET_VERSION", "1")])
    return data


def ocr(body, location):
    import pytesseract

    with Image.open(io.BytesIO(body), formats=["JPEG", "PNG", "TIFF"]) as image:
        if image.width * image.height > 32000000:
            return []
        image.thumbnail((3400, 3400))
        result = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT, timeout=20)
    words = []
    for i, word in enumerate(result["text"]):
        score = float(result["conf"][i])
        if score >= 65 and word.strip():
            words.append((word, score, [result[k][i] for k in ("left", "top", "width", "height")]))
    passages = []
    for start in range(0, len(words), 65):
        chunk = words[start : start + 65]
        if len(chunk) < 2:
            continue
        x = min(w[2][0] for w in chunk)
        y = min(w[2][1] for w in chunk)
        width = max(w[2][0] + w[2][2] for w in chunk) - x
        height = max(w[2][1] + w[2][3] for w in chunk) - y
        passages.append(
            (
                "ocr",
                f"{location} · xywh {x},{y},{width},{height} of {image.width}×{image.height}",
                " ".join(w[0] for w in chunk),
                sum(w[1] for w in chunk) / len(chunk) / 100,
            )
        )
    return passages


def extract(item, body=None):
    meta = item["meta"]

    def display(value):
        return ", ".join(map(str, value)) if isinstance(value, list) else str(value)

    text = " · ".join(display(meta[k]) for k in FIELDS[1:] if meta[k])
    rows = [("metadata", "Catalog", text[:1800], 1.0)]
    rows.extend(
        ("field", f"Field {name} ({num})", f"{name} — {definition}", 1.0)
        for num, name, definition in item["fields"]
    )
    if body:
        try:
            rows.extend(ocr(body, "Preview"))
        except (ValueError, OSError, RuntimeError, Image.DecompressionBombError):
            rows.append(("error", "Preview", "OCR unavailable", 0))
    rows.extend(assets.passages(item))
    return rows


async def inventory(maps=2000, datasets=500):
    chosen = []
    counts = Counter()
    for kind, limit in [("Maps", maps), ("Datasets", datasets)]:
        if limit:
            pool = await asyncio.to_thread(sample, kind, limit * 3)
            allowed = await catalog.eligible_ids([], pool)
            group = [i for i in allowed if i not in chosen][:limit]
            chosen.extend(group)
            counts[kind.lower()] = len(group)
    data = await asyncio.to_thread(inputs, chosen)
    for item in data.values():
        counts["staged_files"] += len(item.get("assets", []))
        counts["images"] += int("image" in item)
        counts["fields"] += len(item["fields"])
        counts["records_with_fields"] += bool(item["fields"])
        counts["metadata_bytes"] += len(json.dumps(item["meta"]).encode())
    return data, dict(counts)


async def build(data, force=False):
    from .visual import bodies

    if not await es.indices.exists(index=INDEX):
        await es.indices.create(index=INDEX, mappings=MAPPING, settings={"number_of_replicas": 0})
    existing = await es.search(
        index=INDEX,
        body={
            "query": {"term": {"kind": "metadata"}},
            "size": 10000,
            "_source": ["revision", "parent"],
        },
    )
    versions = {h["_source"]["parent"]: h["_source"]["revision"] for h in existing["hits"]["hits"]}
    stale = set(versions) - data.keys()
    if stale:
        await es.delete_by_query(
            index=INDEX, query={"terms": {"parent": list(stale)}}, refresh=True
        )
    pending = [key for key, v in data.items() if force or versions.get(key) != v["revision"]]
    stats = Counter()
    sem = asyncio.Semaphore(3)

    async def process(key, images):
        item = data[key]
        image = images.get(item.get("image", (None,))[0])
        async with sem:
            rows = await asyncio.to_thread(extract, item, image)
        docs = []
        for kind, locator, text, confidence in rows:
            stats[kind] += 1
            if kind == "error" or not text.strip():
                continue
            docs.append(
                dict(
                    parent=key,
                    kind=kind,
                    locator=locator,
                    text=text[:2000],
                    confidence=confidence,
                    revision=item["revision"],
                    version=REV,
                    created=datetime.now(UTC).isoformat(),
                    digest=digest([key, kind, locator, text]),
                )
            )
        return docs

    for i in range(0, len(pending), 32):
        batch = pending[i : i + 32]
        images = await asyncio.to_thread(
            bodies, [data[key]["image"][0] for key in batch if "image" in data[key]]
        )
        results = await asyncio.gather(*(process(k, images) for k in batch))
        docs = [doc for group in results for doc in group]
        if any(k in versions for k in batch):
            await es.delete_by_query(index=INDEX, query={"terms": {"parent": batch}}, refresh=True)
        # Write completion markers last so an interrupted batch can be retried.
        docs.sort(key=lambda d: d["kind"] == "metadata")
        for j in range(0, len(docs), 32):
            part = docs[j : j + 32]
            embeddings = await asyncio.to_thread(vectors, [doc["text"] for doc in part])
            ops = []
            for doc, vector in zip(part, embeddings, strict=True):
                ops.extend([{"index": {"_id": doc["digest"]}}, {**doc, "vector": vector}])
            if (await es.bulk(index=INDEX, operations=ops))["errors"]:
                raise RuntimeError("Evidence indexing failed")
        if i % 256 == 0:
            print(i + len(batch), dict(stats), flush=True)
    await es.indices.refresh(index=INDEX)
    return dict(stats, updated=len(pending), removed=len(stale))
