"""Recover text Codes from earlier imports without changing original upload evidence."""

UPGRADE = (
    """WITH legacy AS (
        SELECT resource_id, CASE
            WHEN jsonb_typeof(source_record -> 'b1g_code_s') = 'string'
                THEN source_record ->> 'b1g_code_s'
            WHEN jsonb_typeof(source_record #> '{geomg_v1_source,Code}') = 'string'
                THEN source_record #>> '{geomg_v1_source,Code}'
        END AS code
        FROM resource_import_evidence
    ), restored AS (
        UPDATE resources r SET b1g_code_s = legacy.code,
            lock_version = r.lock_version + 1, updated_at = now()
        FROM legacy
        WHERE r.id = legacy.resource_id AND r.b1g_code_s IS NULL
          AND r.deleted_at IS NULL AND legacy.code ~ '[^[:space:]]'
          AND NOT EXISTS (
              SELECT 1 FROM lifecycle_activity_entries a
              WHERE a.action = 'resource.updated'
                AND a.details ->> 'resource_id' = r.id
                AND (a.details -> 'fields') ? 'b1g_code_s'
          )
        RETURNING r.id, r.lock_version
    )
    INSERT INTO resource_projection_requests(resource_id, resource_version)
        SELECT id, lock_version FROM restored""",
)
