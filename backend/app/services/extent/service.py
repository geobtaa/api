"""Persisted enrichment and index-scoped release selection."""

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar

from shapely import from_wkb
from shapely.ops import unary_union

from app.services.extent.classifier import CATEGORIES, VERSION, Classifier, Reference, fingerprint
from db.database import database

_release = ContextVar("extent_release", default=None)
_classifiers = {}


@contextmanager
def extent_release(release):
    token = _release.set(release)
    try:
        yield
    finally:
        _release.reset(token)


async def load_classifier(release):
    if release in _classifiers:
        return _classifiers[release]
    status = await database.fetch_val(
        "SELECT status FROM overture_releases WHERE release=:release", {"release": release}
    )
    if status != "ready":
        raise RuntimeError(f"Overture release {release} is not validated")
    rows = await database.fetch_all(
        """
        SELECT d.*, ST_AsBinary(l.geometry) AS wkb, l.ambiguous
        FROM gazetteer_overture_divisions d JOIN gazetteer_overture_land l
        ON d.release=l.release AND d.id=l.division_id
        WHERE d.release=:release AND (d.subtype='country' OR
          (d.country='US' AND d.subtype IN ('region','county')))
        """,
        {"release": release},
    )
    references = [
        Reference(
            id=r["id"],
            name=r["name"],
            subtype=r["subtype"],
            country=r["country"],
            region=r["region"],
            state_id=r["state_id"],
            geometry=from_wkb(bytes(r["wkb"])),
            ambiguous=r["ambiguous"],
        )
        for r in rows
    ]
    us = next((r for r in references if r.subtype == "country" and r.country == "US"), None)
    contiguous = [
        r for r in references if r.subtype == "region" and r.region not in {"US-AK", "US-HI"}
    ]
    if us and len(contiguous) == 49:
        references.append(
            Reference(
                us.id,
                "Contiguous United States",
                "country",
                "US",
                None,
                None,
                unary_union([r.geometry for r in contiguous]),
                synthetic=True,
                ambiguous=any(r.ambiguous for r in contiguous),
            )
        )
    classifier = Classifier(references, release)
    # Releases are immutable; limit memory when an operator audits several versions.
    if len(_classifiers) >= 2:
        _classifiers.pop(next(iter(_classifiers)))
    _classifiers[release] = classifier
    return classifier


async def enrich_resource(resource, release, *, persist=True):
    key = fingerprint(resource.get("dcat_bbox"), release)
    params = {"id": str(resource["id"]), "release": release, "version": VERSION}
    saved = await database.fetch_one(
        """
        SELECT fingerprint,result FROM resource_extent
        WHERE resource_id=:id AND release=:release AND classifier_version=:version
        """,
        params,
    )
    if saved and saved["fingerprint"] == key:
        return json.loads(saved["result"]) if isinstance(saved["result"], str) else saved["result"]
    classifier = await load_classifier(release)
    result = classifier.classify(resource.get("dcat_bbox"))
    if persist:
        await database.execute(
            """
            INSERT INTO resource_extent(resource_id,release,classifier_version,fingerprint,result)
            VALUES (:id,:release,:version,:fingerprint,CAST(:result AS jsonb))
            ON CONFLICT(resource_id,release,classifier_version) DO UPDATE SET
              fingerprint=EXCLUDED.fingerprint,result=EXCLUDED.result,updated_at=now()
            """,
            {**params, "fingerprint": key, "result": json.dumps(result)},
        )
    return result


async def index_fields(resource):
    release = _release.get()
    if not release:
        return {}
    result = await enrich_resource(resource, release)
    return {
        "geo_extent": result["category"],
        "geo_extent_state": [s["id"] for s in result["states"]],
        "geo_extent_state_labels": [{"id": s["id"], "name": s["name"]} for s in result["states"]],
        "extent_release": release,
        "extent_classifier_version": VERSION,
    }


async def index_metadata(es, index):
    response = await es.indices.get_mapping(index=index)
    entries = response.body if hasattr(response, "body") else response
    if len(entries) != 1:
        raise RuntimeError("Extent enrichment requires one concrete index")
    name, entry = next(iter(entries.items()))
    return name, dict(entry.get("mappings", {}).get("_meta", {}))


async def prepare_index(es, index, release=None):
    """Pin a new, empty index. Existing indexes can only retain their original release."""
    name, meta = await index_metadata(es, index)
    existing = meta.get("extent_release")
    if release and release != existing:
        if int((await es.count(index=name))["count"]):
            raise RuntimeError("Overture release changes require a fresh atomic reindex")
        classifier = await load_classifier(release)
        meta["extent_state_labels"] = {
            r.id: r.name for r in classifier.references if r.subtype == "region"
        }
        meta.update(extent_release=release, extent_classifier_version=VERSION, extent_ready=False)
        await es.indices.put_mapping(index=name, body={"_meta": meta})
        existing = release
    if existing and meta.get("extent_classifier_version") != VERSION:
        raise RuntimeError("Extent classifier changed; build a fresh index")
    return name, existing


async def validate_index(es, index):
    """Only mark complete indexes ready; no partial results can expose the facet."""
    name, meta = await index_metadata(es, index)
    release = meta.get("extent_release")
    if not release:
        return
    invalid = {
        "bool": {
            "must_not": [
                {
                    "bool": {
                        "filter": [
                            {"term": {"extent_release": release}},
                            {"term": {"extent_classifier_version": VERSION}},
                            {"terms": {"geo_extent": list(CATEGORIES)}},
                        ]
                    }
                }
            ]
        }
    }
    if int((await es.count(index=name, query=invalid))["count"]):
        raise RuntimeError("Incomplete extent index; refusing activation")
    meta["extent_ready"] = True
    await es.indices.put_mapping(index=name, body={"_meta": meta})


async def rebuild_release(es, index):
    """Fresh builds inherit the existing release unless an explicit release is requested."""
    requested = os.getenv("OVERTURE_RELEASE")
    if requested:
        return requested
    if not await es.indices.exists(index=index):
        return None
    _, meta = await index_metadata(es, index)
    return meta.get("extent_release")
