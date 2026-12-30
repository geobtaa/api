from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import AfterValidator
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.contracts import CSV_RESPONSE
from app.api.dependencies import Database, RequestKey, mutation_header
from app.auth import Actor, can_delete_catalog, require_permissions
from app.csv_exchange import csv_line
from app.resources import (
    associations,
    bridge,
    create,
    csv_format,
    csv_io,
    distribution_csv,
    editor,
    exclusion_reports,
    group_publication,
    intake,
    reference,
    relationships,
    search,
    selections,
    service,
    source_linking,
)
from app.resources import preview as resource_preview
from app.resources.association_schemas import AssociationPage
from app.resources.csv_io import CsvCommit, CsvPreview, CsvRequest
from app.resources.schemas import (
    ConfirmPublishedEdit,
    CreatedResource,
    EditorContract,
    ImportCommit,
    ImportPreview,
    ImportRequest,
    ImportResult,
    PublicationChange,
    PublishedEditPreview,
    PublishedResourceUpdate,
    ResourceCreate,
    ResourceDetailResponse,
    ResourcePage,
    ResourceUpdate,
)
from app.sets import group_membership, membership
from app.sets.schemas import SetID
from app.url_ids import decode_id, encode_id

router = APIRouter(prefix="/admin/resources", tags=["resources"])
contract_router = APIRouter(prefix="/admin/contracts", tags=["contracts"])
local_router = APIRouter(prefix="/admin/resources", tags=["development fixtures"])
ResourceID = Annotated[
    str,
    Path(
        min_length=1,
        max_length=2733,
        description=(
            "Canonical URL key: ordinary IDs are literal; unsafe or reserved IDs use ~ "
            "plus unpadded base64url of UTF-8. Stored metadata IDs are unchanged."
        ),
    ),
    AfterValidator(decode_id),
]
Reader = Annotated[Actor, Depends(require_permissions("resources:read"))]
Importer = Annotated[Actor, Depends(require_permissions("resources:import"))]


@router.get(
    "/exclusions/{key}",
    response_class=Response,
    responses=CSV_RESPONSE,
    operation_id="resources_exclusion_report",
    summary="Download excluded Resources from a bulk change",
)
async def exclusion_report(key: UUID, operation: str, actor: Reader, database: Database):
    if operation.startswith("selections:set:"):
        membership.authorize(actor, "resources:associate")
    elif not group_publication.allowed(actor) or not operation.startswith(
        ("sets:publication:", "sources:publication:", "selections:publication:")
    ):
        from app.domain import DomainError

        raise DomainError(404, "not_found", "Report unavailable")
    async with database.connect() as conn:
        content = await exclusion_reports.download(conn, actor, key, operation)
    return Response(
        content,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="excluded-resources.csv"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/source-candidates",
    response_model=source_linking.SourceCandidatePage,
    operation_id="resources_source_candidates",
    summary="List Set reassignment candidates",
)
async def source_candidates(
    actor: Reader,
    database: Database,
    after: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
    set_id: SetID | None = None,
):
    """Page scoped Resource IDs, versions and legacy codes for reviewed Set reassignment.

    Requires human staff Resource read/associate, Set read, and Source read.
    Source ID is derived from the current managing Set.
    b1g_code_s is the current editable Resource Code. Pass next_cursor as after;
    pages are live reads, not a snapshot. Set reassignment rechecks scope and versions.
    """
    return await source_linking.candidates(database, actor, after, limit, set_id)


@router.get(
    "", response_model=ResourcePage, operation_id="resources_list", summary="List resources"
)
async def index(
    actor: Reader,
    database: Database,
    q: Annotated[str, Query(max_length=200)] = "",
    offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    set_id: SetID | None = None,
    filters: Annotated[str, Query(description=search.FILTER_DESCRIPTION)] = "{}",
):
    """Search saved Resources within the actor's Set scope."""
    result = await service.list_resources(
        database, actor, q.strip(), offset, limit, set_id, search.parse_filters(filters)
    )

    result["can_delete"] = can_delete_catalog(actor, "resources")
    result["can_create"] = create.can_create(actor)
    result["can_bulk_edit"] = editor.can_bulk_edit(actor)
    result["can_publish"] = group_publication.allowed(actor)
    result["can_select"] = actor.kind == "user"
    result["can_associate"] = membership.has_permission(actor, "resources:associate") and (
        actor.set_ids is None or bool(actor.set_ids)
    )
    result["can_validate"] = actor.kind == "user" and {
        "jobs:submit",
        "jobs:read",
        "sets:read",
    }.issubset(actor.permissions)
    return result


@router.post(
    "",
    status_code=201,
    response_model=CreatedResource,
    responses={
        201: {
            "headers": {
                "Location": {"description": "Canonical read URL", "schema": {"type": "string"}}
            }
        }
    },
    dependencies=[Depends(mutation_header)],
    operation_id="resources_create",
    summary="Create a Resource draft by hand",
)
async def create_resource(
    command: ResourceCreate,
    actor: Reader,
    database: Database,
    key: RequestKey,
    request: Request,
    response: Response,
):
    """Create a standalone draft or assign it to an accessible Set, including a retired Set.
    A successful create records the draft and Activity together. Duplicate IDs return 409.
    """
    result = await create.create_draft(
        database, actor, command, key, request.app.state.settings.app_version
    )
    response.headers["Location"] = f"/api/v1/admin/resources/{encode_id(result.id)}"
    return result


@router.post(
    "/imports/preview",
    response_model=ImportPreview,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_preview_import",
    summary="Preview JSON Resource import",
)
async def preview(command: ImportRequest, actor: Importer, database: Database):
    """Validate at most 100 JSON records without writes; existing IDs are skipped."""
    return await service.preview(database, actor, command)


@router.post(
    "/imports",
    response_model=ImportResult,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_import",
    summary="Confirm JSON Resource import",
)
async def commit(
    command: ImportCommit, actor: Importer, database: Database, key: RequestKey, request: Request
):
    """Confirm the unchanged preview; atomically create drafts, evidence, and Activity Log."""
    return await service.commit(
        database, actor, command, key, request.app.state.settings.app_version
    )


@contract_router.get(
    "/resources/schema",
    response_model=reference.ResourceReference,
    operation_id="resources_schema_reference",
    summary="View the Resource schema and attribute guide",
)
async def resource_schema(actor: Reader):
    return reference.resource_reference(actor)


@contract_router.get(
    "/resources",
    response_model=EditorContract,
    operation_id="resources_editor_contract",
    summary="Get Resource editor contract",
)
async def editor_contract(actor: Reader, database: Database):
    """Server-owned labels, field types, groups, vocabularies, and edit capability."""
    return await editor.suggested_contract(database, actor)


@router.get(
    "/csv/crosswalk",
    response_class=Response,
    responses=CSV_RESPONSE,
    operation_id="resources_csv_crosswalk",
    summary="Download the Resource import column guide",
)
async def csv_crosswalk(actor: Reader):
    rows = csv_format.crosswalk(csv_io.columns(actor))
    return Response(
        csv_line(["CSV heading", "Technical field", "Import behavior"])
        + "".join(csv_line(r) for r in rows),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="resource-crosswalk.csv"'},
    )


@router.get(
    "/csv/distributions/template",
    response_class=Response,
    responses=CSV_RESPONSE,
    operation_id="distributions_csv_template",
    summary="Download Distribution link template",
)
async def distribution_template(actor: Reader):
    return Response(
        csv_line(distribution_csv.COLUMNS),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="distribution-template.csv"'},
    )


async def csv_connection(database: Database):
    # Validate the selection and stream its rows from the same snapshot.
    async with database.connect() as connection:
        yield await connection.execution_options(isolation_level="REPEATABLE READ")


def csv_scope(
    q: Annotated[str, Query(max_length=200)] = "",
    set_id: SetID | None = None,
    filters: Annotated[str, Query(description=search.FILTER_DESCRIPTION)] = "{}",
    ids: Annotated[list[str] | None, Query()] = None,
    selection_id: Annotated[
        UUID | None,
        Query(
            description="Export current values for a saved selection instead of a search or IDs."
        ),
    ] = None,
):
    return dict(
        q=q.strip(),
        set_id=set_id,
        filters=search.parse_filters(filters),
        ids=ids,
        selection_id=selection_id,
    )


@router.get(
    "/csv/distributions/export",
    response_class=Response,
    responses=CSV_RESPONSE,
    operation_id="distributions_csv_export",
    summary="Export scoped Distribution links",
)
async def distribution_export(
    actor: Reader,
    connection: Annotated[AsyncConnection, Depends(csv_connection)],
    scope: Annotated[dict, Depends(csv_scope)],
):
    """Stream one row per saved link, ordered by Resource ID and link position."""
    from fastapi.responses import StreamingResponse

    return StreamingResponse(
        await csv_io.export(connection, actor, format="distributions", **scope),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="distributions.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/csv/template",
    response_class=Response,
    responses={
        200: {
            "content": {"text/csv": {"schema": {"type": "string"}}},
            "description": "CSV header template download",
            "headers": {
                "Content-Disposition": {
                    "description": "Attachment filename",
                    "schema": {"type": "string"},
                }
            },
        }
    },
    operation_id="resources_csv_template",
    summary="Download CSV template",
)
async def csv_template(actor: Reader, format: csv_format.Format = "labels"):
    """Download Resource field labels by default, or technical headers."""
    from fastapi.responses import Response

    return Response(
        csv_line(csv_io.columns(actor, format)),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="resource-template.csv"'},
    )


@router.get(
    "/csv/export",
    response_class=Response,
    responses={
        200: {
            "content": {"text/csv": {"schema": {"type": "string"}}},
            "description": "Streaming CSV download",
            "headers": {
                "Content-Disposition": {
                    "description": "Attachment filename",
                    "schema": {"type": "string"},
                }
            },
        }
    },
    operation_id="resources_csv_export",
    summary="Export Resources as CSV",
)
async def csv_export(
    actor: Reader,
    connection: Annotated[AsyncConnection, Depends(csv_connection)],
    scope: Annotated[dict, Depends(csv_scope)],
    format: csv_format.Format = "labels",
):
    """Stream scoped Resources. The default uses field labels and pipe-separated lists."""
    from fastapi.responses import StreamingResponse

    return StreamingResponse(
        await csv_io.export(connection, actor, format=format, **scope),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="resources.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/csv/preview",
    response_model=CsvPreview,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_csv_preview",
    summary="Preview CSV import",
)
async def csv_preview(command: CsvRequest, actor: Importer, database: Database):
    """Preview Resource creation, scoped or cross-Set updates, or ordered Distribution groups.

    New Resources may use an accessible Set ID per row or the selected Set.
    Without either, they remain standalone and may be assigned later.
    Matching IDs update existing Resources in place. Publication State accepts draft,
    published or unpublished. Restore retired Resources to Draft first.
    An omitted or blank state keeps the current state or creates a draft.
    State changes require published-edit permission. Publishing validates the metadata
    after applying the row's edits, including for standalone Resources.
    For existing IDs an explicit, different Set ID requests reassignment, including
    from deleted Sets. Both Sets must be in scope and resources:associate is required.
    Source ID, when present, must match the destination Set's Source.
    Preview captures the current revision. Legacy version columns are ignored.
    New IDs use letters, digits, hyphens and underscores. Preserve legacy IDs on update.
    Omitted columns preserve existing values. Blank editable cells clear metadata on update.
    Add/replace link modes group Distributions by Resource and pin versions at preview.
    Display labels are optional. An invalid group leaves that Resource's links unchanged.
    """
    return await csv_io.preview(database, actor, command)


@router.post(
    "/csv/import",
    response_model=CsvPreview,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_csv_import",
    summary="Confirm CSV import",
)
async def csv_import(
    command: CsvCommit, actor: Importer, database: Database, key: RequestKey, request: Request
):
    """Apply the confirmed preview atomically with per-record outcomes and safe retries."""
    return await csv_io.commit(
        database, actor, command, key, request.app.state.settings.app_version
    )


@router.get(
    "/csv/intake",
    response_model=list[intake.Batch],
    operation_id="resources_intake_list",
    summary="List accessible CSV uploads",
)
async def intake_list(
    actor: Importer,
    database: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return await intake.list_batches(database, actor, offset, limit)


@router.get(
    "/csv/intake/{batch_id}",
    response_model=intake.DraftPage,
    operation_id="resources_intake_drafts",
    summary="List pending drafts in an upload",
)
async def intake_drafts(
    batch_id: UUID,
    actor: Importer,
    database: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return await intake.list_drafts(database, actor, batch_id, offset, limit)


@router.get(
    "/csv/intake/{batch_id}/receipt",
    response_model=CsvPreview,
    operation_id="resources_intake_receipt",
    summary="Read original upload outcomes",
)
async def intake_receipt(batch_id: UUID, actor: Importer, database: Database):
    return await intake.receipt(database, actor, batch_id)


@router.patch(
    "/csv/intake/{batch_id}/rows/{number}",
    response_model=intake.Draft,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_intake_edit",
    summary="Edit a pending CSV draft",
)
async def intake_edit(
    batch_id: UUID,
    number: int,
    command: intake.Edit,
    actor: Importer,
    database: Database,
    key: RequestKey,
):
    return await intake.edit(database, actor, batch_id, number, command, key)


@router.post(
    "/csv/intake/{batch_id}/assignments/preview",
    response_model=CsvPreview,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_intake_preview",
    summary="Preview assignment of pending drafts",
)
async def intake_preview(
    batch_id: UUID, command: intake.Assignment, actor: Importer, database: Database
):
    return await intake.assign(database, actor, batch_id, command)


@router.post(
    "/csv/intake/{batch_id}/assignments",
    response_model=CsvPreview,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_intake_assign",
    summary="Confirm assignment of pending drafts",
)
async def intake_assign(
    batch_id: UUID,
    command: intake.ConfirmAssignment,
    actor: Importer,
    database: Database,
    key: RequestKey,
    request: Request,
):
    return await intake.assign(
        database, actor, batch_id, command, key, request.app.state.settings.app_version
    )


@router.get(
    "/facets",
    response_model=list[search.FacetDefinition],
    operation_id="resources_facet_contract",
    summary="List Resource facets",
)
async def facet_contract(actor: Reader, database: Database):
    """Resource Advanced Search facets. Legacy filter keys remain valid in saved URLs."""
    async with database.connect() as connection:
        overlays = await search.has_overlays(connection)
    return [
        {"field": field, "label": search.FACETS[field][0]}
        for field in search.BUILDER_FACETS
        if field != "map_overlay" or overlays
    ]


@router.get(
    "/facets/{field}",
    response_model=search.FacetPage,
    operation_id="resources_facet_values",
    summary="List facet values",
)
async def facet_values(
    field: str,
    actor: Reader,
    database: Database,
    q: str = "",
    set_id: SetID | None = None,
    filters: Annotated[str, Query(description=search.FILTER_DESCRIPTION)] = "{}",
    term: str = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    sort: search.FacetSort = "count_desc",
):
    """Search/page facet counts within actor scope, excluding this field's selections."""
    return await search.facets(
        database, actor, field, q.strip(), set_id, filters, term.strip(), offset, limit, sort
    )


@local_router.post(
    "/bridge/batches",
    response_model=bridge.BridgeResult,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_bridge_batch",
    summary="Stage a local Bridge batch",
)
async def bridge_batch(
    command: bridge.BridgeBatch,
    actor: Importer,
    database: Database,
    key: RequestKey,
    request: Request,
):
    """Local create-only Bridge staging; atomic aggregate writes and replayable batch outcomes."""
    if request.app.state.settings.app_env not in {"development", "test"}:
        from app.domain import DomainError

        raise DomainError(403, "local_only", "Bridge staging is only available locally")
    return await bridge.commit(
        database, actor, command, key, request.app.state.settings.app_version
    )


@router.post(
    "/selections",
    status_code=201,
    responses={
        201: {
            "headers": {
                "Location": {"description": "Canonical read URL", "schema": {"type": "string"}}
            }
        }
    },
    response_model=selections.SelectionSummary,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_snapshot_selection",
    summary="Create immutable Resource selection",
)
async def snapshot_selection(
    response: Response,
    command: selections.SelectionRequest,
    actor: Reader,
    database: Database,
    key: RequestKey,
):
    """Snapshot all matching IDs and versions with the shared search predicates."""
    result = await selections.create(database, actor, command, key)
    response.headers["Location"] = f"/api/v1/admin/resources/selections/{result['selection_id']}"
    return result


@router.get(
    "/selections/{selection_id}",
    response_model=selections.SelectionPage,
    operation_id="resources_selection_page",
    summary="Get Resource selection",
)
async def selection_page(
    selection_id: UUID,
    actor: Reader,
    database: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
):
    return await selections.page(database, actor, selection_id, offset, limit)


@router.get(
    "/{resource_id}",
    response_model=ResourceDetailResponse,
    operation_id="resources_get",
    summary="Get a Resource",
)
async def detail(actor: Reader, database: Database, resource_id: ResourceID):
    """Read canonical Resource metadata and separate, immutable import evidence."""
    return await service.detail(database, actor, resource_id)


@router.patch(
    "/{resource_id}",
    response_model=ResourceDetailResponse,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_update_resource",
    summary="Update a Resource",
)
async def update_resource(
    command: ResourceUpdate,
    actor: Reader,
    database: Database,
    key: RequestKey,
    request: Request,
    resource_id: ResourceID,
):
    """Apply supplied fields to the current draft or unpublished Resource and log the edit."""
    return await editor.edit(
        database, actor, resource_id, command, key, request.app.state.settings.app_version
    )


@router.get(
    "/{resource_id}/metadata",
    response_model=dict[str, object],
    operation_id="resources_preview_metadata",
    summary="Get Resource preview metadata",
)
async def preview_metadata(
    actor: Reader,
    database: Database,
    resource_id: ResourceID,
):
    """Saved Aardvark metadata for OGM Viewer; excludes internal administration and evidence."""
    from fastapi.responses import JSONResponse

    return JSONResponse(
        await resource_preview.record(database, actor, resource_id),
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/{resource_id}/associations/{family}",
    response_model=AssociationPage,
    operation_id="resources_resource_associations",
    summary="List Resource association rows",
)
async def resource_associations(
    family: Literal[
        "relationships",
        "downloads",
        "licensed-accesses",
        "assets",
        "data-dictionaries",
        "dictionary-entries",
    ],
    actor: Reader,
    database: Database,
    response: Response,
    resource_id: ResourceID,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Read association rows within Set scope; staff Resource editor access is required.

    Includes protected dictionary staff notes and licensed-access metadata. Not a
    public delivery endpoint. Relationships are outgoing edges, without resolving
    or exposing target Resource records. Mutations are not part of this contract.
    """
    response.headers["Cache-Control"] = "no-store"
    return await associations.page(database, actor, resource_id, family, offset, limit)


@router.get(
    "/{resource_id}/relationships",
    response_model=relationships.RelationshipPage,
    operation_id="resources_relationship_navigation",
    summary="List Resource relationships",
)
async def relationship_navigation(
    actor: Reader,
    database: Database,
    response: Response,
    resource_id: ResourceID,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Navigate saved metadata relationships and visible inverse links; no stored edge writes."""
    response.headers["Cache-Control"] = "no-store"
    return await relationships.page(database, actor, resource_id, offset, limit)


@router.put(
    "/{resource_id}/set",
    response_model=membership.AssociationResponse,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_associate",
    summary="Assign, change or clear a Resource's managing Set",
)
async def associate(
    command: membership.Association,
    actor: Reader,
    database: Database,
    key: RequestKey,
    request: Request,
    resource_id: ResourceID,
):
    """Change the managing Set of a Resource at its current lock_version.

    source_set_id is the current Set (null for a standalone Resource); target_set_id is
    the destination (null makes the Resource standalone). Any publication state may move,
    including into or out of retired Sets. The destination must exist and both Sets must
    be in the actor's scope. No confirmation or reason is required; an optional reason is
    kept in Activity. Each Set involved records a resource.associated Activity entry.
    The Resource ID never changes.
    """
    return await membership.associate(
        database, actor, resource_id, command, key, request.app.state.settings.app_version
    )


@router.put(
    "/{resource_id}/publication",
    response_model=ResourceDetailResponse,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_change_publication",
    summary="Change a saved Resource’s publication state",
)
async def change_publication(
    command: PublicationChange,
    actor: Reader,
    database: Database,
    request: Request,
    resource_id: ResourceID,
    key: RequestKey,
):
    """Change the publication state of the saved version. Requires published-edit access."""
    saved = await editor.edit(
        database, actor, resource_id, command, key, request.app.state.settings.app_version
    )
    if request.app.state.settings.app_env == "dev2":
        return await editor.wait_for_public_read(database, saved)
    return saved


@router.post(
    "/{resource_id}/published-edits/preview",
    response_model=PublishedEditPreview,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_preview_published_edit",
)
async def preview_published_edit(
    command: PublishedResourceUpdate,
    actor: Reader,
    database: Database,
    request: Request,
    resource_id: ResourceID,
):
    """Preview public metadata changes to a single visible published Resource."""
    return await editor.edit(
        database,
        actor,
        resource_id,
        command,
        None,
        request.app.state.settings.app_version,
        dry_run=True,
        published=True,
    )


@router.post(
    "/{resource_id}/published-edits",
    response_model=ResourceDetailResponse,
    dependencies=[Depends(mutation_header)],
    operation_id="resources_confirm_published_edit",
)
async def confirm_published_edit(
    command: ConfirmPublishedEdit,
    actor: Reader,
    database: Database,
    request: Request,
    resource_id: ResourceID,
    key: RequestKey,
):
    """Commit the previewed edit and report when the public read path serves its revision."""
    saved = await editor.edit(
        database,
        actor,
        resource_id,
        command.edit,
        key,
        request.app.state.settings.app_version,
        published=True,
        preview_id=command.preview_id,
    )
    if request.app.state.settings.app_env == "dev2":
        return await editor.wait_for_public_read(database, saved)
    return saved


@router.get(
    "/selections/{selection_id}/publication",
    response_model=group_publication.PublicationSummary,
    operation_id="selections_publication_summary",
    summary="Count selected Resources by publication state",
)
async def publication_summary(selection_id: UUID, actor: Reader, database: Database):
    return await group_publication.preview(database, actor, "selections", selection_id)


@router.put(
    "/selections/{selection_id}/publication",
    response_model=group_publication.GroupPublicationResult,
    dependencies=[Depends(mutation_header)],
    operation_id="selections_change_publication",
    summary="Change publication for selected Resources",
)
async def change_group_publication(
    selection_id: UUID,
    command: group_publication.GroupPublicationChange,
    request: Request,
    database: Database,
    key: RequestKey,
    actor: Reader,
):
    return await group_publication.change(
        database,
        actor,
        "selections",
        selection_id,
        command,
        key,
        request.app.state.settings.app_version,
    )


@router.put(
    "/selections/{selection_id}/set",
    response_model=group_membership.GroupAssociationResult,
    dependencies=[Depends(mutation_header)],
    operation_id="selections_change_set",
    summary="Assign, change or clear the Set for selected Resources",
)
async def change_selection_set(
    selection_id: UUID,
    command: group_membership.GroupAssociation,
    request: Request,
    database: Database,
    key: RequestKey,
    actor: Reader,
):
    """Move every selected Resource to target_set_id, or make them standalone with null.

    Requires resources:associate and access to the destination Set. Resources already in the
    destination are unchanged. Resources changed since the selection was saved or with active
    jobs are excluded and reported per row; the rest move in one transaction. Each Set
    involved records a resource.associated Activity entry per Resource. IDs never change.
    """
    return await group_membership.associate_selection(
        database,
        actor,
        selection_id,
        command,
        key,
        request.app.state.settings.app_version,
    )
