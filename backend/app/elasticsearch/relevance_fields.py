"""Shared mapping/query fields for catalog relevance."""

# Keep source field mappings intact. Elasticsearch copies these values into
# a text field where ordinary keywords and literal phrases can use different analyzers.
KEYWORD_METADATA_FIELD = "catalog_keyword_metadata"
LANGUAGE_TERMS_FIELD = "catalog_language_terms"
KEYWORD_METADATA_SOURCES = (
    "gbl_displayNote_sm",
    "dct_identifier_sm",
    "dct_temporal_sm",
    "dct_issued_s",
    "gbl_indexYear_im",
    "gbl_dateRange_drsim",
    "dct_format_s",
    "b1g_geodcat_spatialResolutionAsText_sm",
    "b1g_dcat_spatialResolutionInMeters_s",
    "b1g_dct_conformsTo_sm",
    "b1g_dct_provenance_sm",
    "b1g_dct_provenanceStatement_sm",
    "dct_rights_sm",
    "dct_license_sm",
    "license_search_labels",
)

SEARCH_FIELD_WEIGHTS = {
    "dct_title_s": 3,
    "dct_alternative_sm": 2,
    "dct_description_sm": 2,
    "summary": 2,
    "dct_creator_sm": 2,
    "dct_subject_sm": 1.5,
    "dcat_keyword_sm": 1.5,
    "dct_publisher_sm": 1,
    "schema_provider_s": 1,
    "dct_spatial_sm": 1,
    "dcat_theme_sm": 1,
    "gbl_resourceClass_sm": 1,
    "gbl_resourceType_sm": 1,
    "b1g_localCollectionLabel_sm": 1,
    "collection_titles": 1,
    KEYWORD_METADATA_FIELD: 1,
}
