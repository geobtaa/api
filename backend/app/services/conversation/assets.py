"""Offline, rights-reviewed files only. No dereferencing patron or catalog URLs."""

import hashlib
import json
import os
import subprocess
from pathlib import Path


def manifest():
    root = os.getenv("CONVERSATION_STAGED_ASSETS")
    if not root:
        return {}
    entries = json.loads((Path(root) / "manifest.json").read_text())
    return {str(e["distribution_id"]): e for e in entries if e.get("permitted") is True}


def approved(links, entries=None):
    if entries is None:
        entries = manifest()
    out = []
    for num, url, _stamp in links:
        entry = entries.get(str(num))
        if entry and entry["source"] == url:
            out.append(entry)
    return out[:4]


def passages(item):
    from .enrichment import ocr

    for entry in item.get("assets", []):
        root = Path(os.environ["CONVERSATION_STAGED_ASSETS"]).resolve()
        path = (root / entry["file"]).resolve()
        if not path.is_relative_to(root) or path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("Invalid staged asset")
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != entry["sha256"]:
            raise ValueError("Staged file revision changed")
        source = f"Distribution {entry['distribution_id']}"
        if entry["kind"] == "documentation":
            text = subprocess.run(
                ["pdftotext", "-layout", "-f", "1", "-l", "40", "-", "-"],
                input=body,
                capture_output=True,
                check=True,
                timeout=20,
            ).stdout.decode("utf8", "replace")
            for page, value in enumerate(text[:180000].split("\f"), 1):
                words = value.split()
                for start in range(0, len(words), 100):
                    yield (
                        "document",
                        f"{source} · p. {page} · word {start + 1}",
                        " ".join(words[start : start + 100]),
                        1.0,
                    )
        elif entry["kind"] in {"iiif", "image"}:
            yield from ocr(body, f"{source} · canvas {int(entry.get('canvas', 1))}")
