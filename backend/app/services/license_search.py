"""Search labels for license URLs found in BTAA metadata."""

from urllib.parse import urlsplit

_LABELS = {
    "cc-by": "Creative Commons Attribution (CC BY)",
    "cc-by-sa": "Creative Commons Attribution ShareAlike (CC BY-SA)",
    "cc-by-nd": "Creative Commons Attribution NoDerivatives (CC BY-ND)",
    "cc-by-nc": "Creative Commons Attribution NonCommercial (CC BY-NC)",
    "cc-by-nc-sa": "Creative Commons Attribution NonCommercial ShareAlike (CC BY-NC-SA)",
    "cc-by-nc-nd": "Creative Commons Attribution NonCommercial NoDerivatives (CC BY-NC-ND)",
    "cc-zero": "Creative Commons CC0 Public Domain Dedication",
    "public-domain-mark": "Creative Commons Public Domain Mark",
    "odc-odbl": "Open Data Commons Open Database License (ODbL)",
    "odc-by": "Open Data Commons Attribution License (ODC-By)",
    "odc-pddl": "Open Data Commons Public Domain Dedication and License (PDDL)",
}


def _license_label(value: str) -> str | None:
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return None
    if url.scheme not in {"http", "https"}:
        return None
    host = url.netloc.lower().removeprefix("www.")
    path = url.path.strip("/").split("/")
    match host, path:
        case "creativecommons.org", ["licenses", code, *_]:
            return _LABELS.get(f"cc-{code}")
        case "creativecommons.org", ["publicdomain", "zero", *_] | [
            "share-your-work",
            "public-domain",
            "cc0",
        ]:
            return _LABELS["cc-zero"]
        case "creativecommons.org", ["publicdomain", "mark", *_]:
            return _LABELS["public-domain-mark"]
        case "opendatacommons.org", ["licenses", code, *_]:
            return _LABELS.get(f"odc-{code}")
        case "opendefinition.org", ["licenses", code]:
            return _LABELS.get(code)
    return None


def license_search_labels(values: list[str] | str | None) -> list[str]:
    """Deduplicate family labels while preserving the original license metadata."""
    if isinstance(values, str):
        values = [values]
    labels = []
    for value in values or []:
        if isinstance(value, str):
            label = _license_label(value)
            if label and label not in labels:
                labels.append(label)
    return labels
