"""Elasticsearch-only extent facets: no reference database work on search requests."""

from fastapi import HTTPException

from app.services.extent.classifier import CATEGORIES, LABELS, VERSION

FIELDS = frozenset({"geo_extent", "geo_extent_state"})


def aggregation(field, size=None):
    result = {"terms": {"field": field, "size": size or (9 if field == "geo_extent" else 51)}}
    if field == "geo_extent_state":
        result["aggs"] = {
            "display": {
                "top_hits": {
                    "size": 1,
                    "_source": {"includes": ["geo_extent_state_labels"]},
                }
            }
        }
    return result


def bucket_label(field, bucket):
    key = str(bucket["key"])
    if field == "geo_extent":
        return LABELS.get(key, key)
    for hit in bucket.get("display", {}).get("hits", {}).get("hits", []):
        for state in hit.get("_source", {}).get("geo_extent_state_labels", []):
            if state["id"] == key:
                return state["name"]
    return bucket.get("label", key)


def ordered_buckets(field, buckets):
    if field == "geo_extent":
        return sorted(
            buckets, key=lambda b: CATEGORIES.index(b["key"]) if b["key"] in CATEGORIES else 99
        )
    return sorted(buckets, key=lambda b: bucket_label(field, b).casefold())


async def readiness(es, index, *filters):
    """Pin the lookup to a concrete index and reject explicit filters before activation."""
    requested = any(isinstance(f, dict) and FIELDS.intersection(f) for f in filters)
    try:
        response = await es.indices.get_mapping(index=index, filter_path="*.mappings._meta")
        entries = response.body if hasattr(response, "body") else response
        if not isinstance(entries, dict) or len(entries) != 1:
            raise ValueError("No single index")
        name, entry = next(iter(entries.items()))
        meta = entry.get("mappings", {}).get("_meta", {})
        ready = (
            meta.get("extent_ready") is True and meta.get("extent_classifier_version") == VERSION
        )
    except Exception:
        if requested:
            raise HTTPException(503, "Geographic extent is not ready") from None
        return index, False, "unavailable", {}
    if requested and not ready:
        raise HTTPException(503, "Geographic extent requires a completed Overture reindex")
    return (
        name,
        ready,
        str(meta.get("search_revision", "initial")),
        meta.get("extent_state_labels", {}),
    )
