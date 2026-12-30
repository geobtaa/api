"""Build GeoLibre launch links from public, browser-readable distributions."""

import os
import re
from collections import Counter
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from uuid import UUID

# Public file collections checked in the hosted viewer. Keep these scoped to
# dataset paths on providers that serve other kinds of content on the same host.
PUBLIC_COLLECTIONS = {
    "assets.geolibre.app": "/data/",
    "data.source.coop": "/giswqs/opengeos/",
    "geobtaa-assets-prod.s3.us-east-2.amazonaws.com": "/store/asset/",
}
PMTILES_URI = "https://github.com/protomaps/PMTiles"
FORMAT_BY_URI = {
    "http://geojson.org/geojson-spec.html": "GeoJSON",
    PMTILES_URI: "PMTiles",
    "https://github.com/cogeotiff/cog-spec": "COG",
}
FILE_SUFFIXES = {
    "GeoJSON": {".geojson", ".json"},
    "GeoParquet": {".parquet", ".geoparquet"},
    "PMTiles": {".pmtiles"},
    "COG": {".tif", ".tiff"},
}
DOWNLOAD_FORMATS = {name.casefold(): name for name in FILE_SUFFIXES}
DOWNLOAD_FORMATS["cloud optimized geotiff"] = "COG"


# The format is explicit in the distribution. Give external readers an
# extension without forwarding storage URLs or changing the catalog record.
ASSET_EXTENSIONS = {
    "PMTiles": "pmtiles",
    "GeoJSON": "geojson",
    "GeoParquet": "parquet",
    "COG": "tif",
}


def _managed_file(url: str, format_name: str) -> str | None:
    base = os.getenv("APPLICATION_URL", "").rstrip("/").removesuffix("/api/v1")
    prefix = f"{base}/admin/api/v1/asset-files/"
    if not base.startswith("https://") or not url.startswith(prefix):
        return None
    version = url.removeprefix(prefix)
    try:
        if str(UUID(version)) != version:
            return None
    except ValueError:
        return None
    return f"{url}.{ASSET_EXTENSIONS[format_name]}"


def _eligible_file(url: str, format_name: str) -> bool:
    if (
        url != url.strip()
        or not url.isprintable()
        or "\\" in url
        or re.search(r"%(?![0-9a-fA-F]{2})", url)
    ):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False

    # Match the entire authority to exclude userinfo, custom ports and lookalike hosts.
    prefix = PUBLIC_COLLECTIONS.get(parts.netloc.lower())
    path = unquote(parts.path)
    if parts.scheme != "https" or not prefix or not path.startswith(prefix) or parts.fragment:
        return False
    if ".." in path.split("/") or "\\" in path or not path.isprintable():
        return False
    # Forward only ordinary dataset selectors. Credentials and expiring signatures
    # should never become part of the external launch URL.
    if any(
        key.lower() not in {"layer", "version", "v", "bbox", "limit"}
        for key, _ in parse_qsl(parts.query, keep_blank_values=True)
    ):
        return False
    return PurePosixPath(parts.path).suffix.lower() in FILE_SUFFIXES[format_name]


# These public services returned GeoJSON with browser CORS enabled. GeoServer
# and ArcGIS WFS advertise different output-format names.
WFS_ENDPOINTS = {
    "https://cugir.library.cornell.edu/geoserver/cugir/wfs": "application/json",
    "https://geoservices.lib.berkeley.edu/geoserver/wfs": "application/json",
    "https://maps-public.geo.nyu.edu/geoserver/sdr/wfs": "application/json",
    (
        "https://data.isgs.illinois.edu/arcgis/services/Geology/"
        "Bedrock_Geology_500K_2005/MapServer/WFSServer"
    ): "GEOJSON",
}
FEATURE_API_ROOTS = (
    "https://demo.pygeoapi.io/stable",
    "https://demo.pygeoapi.io/master",
    "https://demo.ldproxy.net/daraa",
)
PREVIEW_LIMIT = 100
WFS_URI = "http://www.opengis.net/def/serviceType/ogc/wfs"
FEATURE_REFERENCE_URIS = {
    "http://www.opengis.net/def/serviceType/ogcapi-features",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0",
    "http://schema.org/url",
    "http://schema.org/downloadUrl",
    "http://geojson.org/geojson-spec.html",
}


def _service_preview(uri: str, url: str, identifier: str | None) -> tuple[str, str] | None:
    if not url.startswith("https://") or not url.isprintable() or url != url.strip():
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.fragment or "\\" in url:
        return None
    endpoint = parts._replace(query="").geturl().rstrip("/")
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    query = {key.lower(): value for key, value in pairs}
    if len(query) != len(pairs):
        return None

    if uri == WFS_URI and endpoint in WFS_ENDPOINTS:
        if query.keys() - {"service", "version", "request", "typename", "typenames"}:
            return None
        layer = query.get("typenames") or query.get("typename") or identifier
        if not layer or not re.fullmatch(r"[\w.:-]+", layer):
            return None
        params = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": layer,
            "outputFormat": WFS_ENDPOINTS[endpoint],
            "count": PREVIEW_LIMIT,
        }
        if params["outputFormat"] == "application/json":
            params["srsName"] = "CRS:84"
        return "WFS", endpoint + "?" + urlencode(params)

    if uri not in FEATURE_REFERENCE_URIS or query.keys() - {"bbox", "limit", "f"}:
        return None
    for root in FEATURE_API_ROOTS:
        prefix = root + "/collections/"
        if not endpoint.startswith(prefix):
            continue
        collection = endpoint.removeprefix(prefix).removesuffix("/items")
        if not re.fullmatch(r"[\w.:-]+", collection) or collection in {".", ".."}:
            return None
        limit = query.get("limit", str(PREVIEW_LIMIT))
        if not re.fullmatch(r"[1-9][0-9]{0,8}", limit):
            return None
        params = {"f": "json", "limit": min(PREVIEW_LIMIT, int(limit))}
        if "bbox" in query:
            if not re.fullmatch(r"-?\d+(?:\.\d+)?(?:,-?\d+(?:\.\d+)?){3}", query["bbox"]):
                return None
            params["bbox"] = query["bbox"]
        return "OGC API Features", prefix + collection + "/items?" + urlencode(params)
    return None


def geolibre_links(references: dict, identifier: str | None = None) -> list[dict[str, str]]:
    # OGM Viewer assigns each distinct typed archive a tab in reference order.
    # Reserve those positions even when GeoLibre cannot open one of the archives.
    archives = references.get(PMTILES_URI, [])
    archive_numbers = {}
    for entry in archives if isinstance(archives, list) else [archives]:
        url = entry.get("url") if isinstance(entry, dict) else entry
        if isinstance(url, str) and url.strip():
            archive_numbers.setdefault(url.strip(), len(archive_numbers) + 1)

    candidates = set()
    for uri, value in references.items():
        for entry in value if isinstance(value, list) else [value]:
            url = entry.get("url") if isinstance(entry, dict) else entry
            label = entry.get("label") if isinstance(entry, dict) else None
            label = label.strip() if isinstance(label, str) else ""
            if isinstance(url, str) and (service := _service_preview(uri, url, identifier)):
                name, target = service
                candidates.add((name, label if label.casefold() != name.casefold() else "", target))
                continue
            format_name = FORMAT_BY_URI.get(uri)
            if uri == "http://schema.org/downloadUrl":
                format_name = DOWNLOAD_FORMATS.get(label.casefold())
            if not format_name or not isinstance(url, str):
                continue
            managed = _managed_file(url, format_name)
            if managed or _eligible_file(url, format_name):
                # Prefer a layer label over a generic format label for the same URL.
                layer = "" if label.casefold() in DOWNLOAD_FORMATS else label
                candidates.add((format_name, layer, url))
                if format_name == "PMTiles":
                    # Eligible download-only archives follow the viewer tabs.
                    archive_numbers.setdefault(url, len(archive_numbers) + 1)

    unique = {}
    for fmt, layer, url in sorted(candidates, key=lambda item: (not item[1], *item)):
        unique.setdefault(url, (fmt, layer))

    counts = Counter(fmt for fmt, _ in unique.values())
    numbers = Counter()
    links = []

    def link_order(item):
        url, (fmt, layer) = item
        return fmt, archive_numbers[url] if fmt == "PMTiles" else 0, layer, url

    for url, (fmt, layer) in sorted(unique.items(), key=link_order):
        numbers[fmt] += 1
        label = f"{fmt} {numbers[fmt]}" if counts[fmt] > 1 else fmt
        if fmt == "PMTiles" and len(archive_numbers) > 1:
            label = f"PMTiles {archive_numbers[url]}"
        if layer:
            label += f" — {layer}"
        target = _managed_file(url, fmt) or url
        links.append(
            {"label": label, "url": f"https://web.geolibre.app/?data={quote(target, safe='')}"}
        )
    return links
