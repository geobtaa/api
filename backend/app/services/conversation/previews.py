"""Local, display-only thumbnails. No provider, index or remote fetch needed."""

import io

from PIL import Image
from sqlalchemy import select

from app.services.conversation.catalog import public_rows
from db.models import generated_visual_asset_links as links
from db.models import generated_visual_assets as assets
from db.models import resource_thumbnail_state as state
from db.models import resources
from db.session import sync_engine


def public_thumbnails():
    """Select one local thumbnail link per published, public record with a successful preview."""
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


def for_records(ids: list[str]) -> dict[str, str]:
    """Resolve only the bounded, already scoped evidence set for this turn."""
    if not ids:
        return {}
    stmt = public_thumbnails().where(links.c.resource_id.in_(ids)).add_columns(assets.c.body)
    with sync_engine.connect() as db:
        rows = db.execute(stmt).all()
    images = {}
    for rid, _, _, body in rows:
        try:
            images[rid] = clean_preview(bytes(body))
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return images
