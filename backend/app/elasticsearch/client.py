import logging
import os

from dotenv import load_dotenv
from elasticsearch import AsyncElasticsearch, BadRequestError

try:
    load_dotenv()
except (OSError, PermissionError):
    # In sandboxed environments, .env may be unreadable. Continue with defaults/env.
    pass

# Create the AsyncElasticsearch client with proper timeout and retry settings
# Note: Connection pooling is handled automatically by the elasticsearch library
# The "too many open files" issue is addressed by configuring ulimits on the host system
# See scripts/setup_elasticsearch_ulimits.sh for host-level configuration
es = AsyncElasticsearch(
    os.getenv("ELASTICSEARCH_URL", "http://elasticsearch:9200"),
    verify_certs=False,  # For development only
    ssl_show_warn=False,  # For development only
    request_timeout=60,  # Increase timeout to 60 seconds
    retry_on_timeout=True,  # Retry on timeout
    max_retries=3,  # Maximum number of retries
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)


async def ensure_index_fields(client, index_name, mappings=None):
    """Install additive mappings before a writer can infer incompatible field types."""
    from .mappings import INDEX_MAPPING
    from .relevance_fields import KEYWORD_METADATA_FIELD, KEYWORD_METADATA_SOURCES

    if mappings is None:
        mappings = await client.indices.get_mapping(index=index_name)

    canonical = INDEX_MAPPING["mappings"]["properties"]
    for concrete_index, entry in mappings.items():
        existing = entry["mappings"].get("properties", {})
        missing = {
            name: canonical[name]
            for name in ("ogm_repo", "coverage_year_range")
            if name not in existing
        }
        # On existing v2 indices, rewriting source documents only populates
        # metadata search if copy_to and the field's text subfields are installed.
        if KEYWORD_METADATA_FIELD in existing:
            for name in KEYWORD_METADATA_SOURCES:
                field = existing.get(name, {})
                targets = field.get("copy_to", [])
                if isinstance(targets, str):
                    targets = [targets]
                required = canonical[name]
                if (
                    KEYWORD_METADATA_FIELD not in targets
                    or required.get("fields", {}).keys() - field.get("fields", {}).keys()
                ):
                    missing[name] = {
                        **required,
                        "copy_to": list(dict.fromkeys([*targets, KEYWORD_METADATA_FIELD])),
                    }
        if missing:
            await client.indices.put_mapping(index=concrete_index, properties=missing)


async def init_elasticsearch(*, for_source_reindex: bool = False):
    """Initialize Elasticsearch index and mappings."""
    from .mappings import INDEX_MAPPING

    index_name = os.getenv("ELASTICSEARCH_INDEX", "btaa_geospatial_api")

    try:
        # Test the connection
        info = await es.info()
        logger.info(f"Connected to Elasticsearch cluster: {info['cluster_name']}")

        # Check if index exists
        exists = await es.indices.exists(index=index_name)
        if not exists:
            logger.info(f"Creating index {index_name}")
            try:
                await es.indices.create(
                    index=index_name,
                    mappings=INDEX_MAPPING["mappings"],
                    settings=INDEX_MAPPING["settings"],
                )
                return
            except BadRequestError as e:
                # Race-safe: another process may create the index between exists() and create().
                error_type = ""
                try:
                    error_type = (e.body or {}).get("error", {}).get("type", "")
                except Exception:
                    error_type = ""
                if error_type == "resource_already_exists_exception":
                    logger.info(
                        "Index %s was created by another process; continuing initialization",
                        index_name,
                    )
                else:
                    raise
        else:
            logger.info(f"Index {index_name} already exists")
        if for_source_reindex:
            # A completed source pass marks v2 ready. Apply the entire schema
            # before writing, including when another process created the index.
            await es.indices.put_mapping(
                index=index_name, properties=INDEX_MAPPING["mappings"]["properties"]
            )
        else:
            await ensure_index_fields(es, index_name)

    except Exception as e:
        logger.error(f"Elasticsearch initialization error: {str(e)}", exc_info=True)
        raise


async def close_elasticsearch():
    """Close the Elasticsearch connection."""
    try:
        await es.close()
    except RuntimeError as e:
        # Handle event loop issues that can occur in test environments
        # when using pytest-asyncio with session-scoped fixtures
        if "attached to a different loop" in str(e):
            logger.warning(
                "Could not close Elasticsearch client due to event loop conflict. "
                "This can occur in test environments and is usually safe to ignore."
            )
            # In test environments, the fixture will handle cleanup
            return
        raise
