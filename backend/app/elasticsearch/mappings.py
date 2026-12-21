from .relevance_fields import (
    KEYWORD_METADATA_FIELD,
    KEYWORD_METADATA_SOURCES,
    LANGUAGE_TERMS_FIELD,
    SEARCH_FIELD_WEIGHTS,
)

INDEX_MAPPING = {
    "mappings": {
        "properties": {
            "id": {"type": "keyword"},
            "dct_title_s": {
                "type": "text",
                # Guard against "immense term" failures for very long titles:
                # keyword terms > 32766 bytes cause document_parsing_exception.
                "fields": {
                    "keyword": {
                        "type": "keyword",
                        "normalizer": "lowercase",
                        "ignore_above": 8191,
                    }
                },
            },
            "dct_spatial_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "gbl_resourceClass_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "gbl_resourceType_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "gbl_indexYear_im": {"type": "integer"},
            "coverage_year_range": {"type": "integer_range"},
            "time_period": {"type": "keyword"},
            "dct_language_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "dct_creator_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "schema_provider_s": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            # OpenGeoMetadata repo facet/filter (derived at index-time from b1g_adminTags_sm)
            "ogm_repo": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 256}},
            },
            "dct_accessRights_s": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "publication_state": {"type": "keyword"},
            # Match the keyword subfield of existing dynamically mapped import IDs.
            "import_id": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "gbl_suppressed_b": {"type": "boolean"},
            "gbl_georeferenced_b": {"type": "boolean"},
            "b1g_georeferenced_allmaps_b": {"type": "boolean"},
            "dct_alternative_sm": {
                "type": "text",
                "fields": {
                    "keyword": {
                        "type": "keyword",
                        "normalizer": "lowercase",
                        "ignore_above": 8191,
                    }
                },
            },
            "dct_description_sm": {
                "type": "text",
                # NOTE: descriptions can be extremely long; ensure oversized terms are dropped
                # rather than rejecting the entire document.
                "fields": {
                    "keyword": {
                        "type": "keyword",
                        "normalizer": "lowercase",
                        "ignore_above": 8191,
                    }
                },
            },
            "dct_publisher_sm": {
                "type": "text",
                "fields": {
                    "keyword": {
                        "type": "keyword",
                        "ignore_above": 8191,
                    }
                },
            },
            "dct_subject_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "dcat_theme_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            "dcat_keyword_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            # Relationship filter: children list parent ID(s) here; used for "Has part" search.
            "dct_isPartOf_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            # Members list collection ID(s) here; used for "Collection records" search filter.
            "pcdm_memberOf_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            # Local collection label (facet in Full Details, filterable).
            "b1g_localCollectionLabel_sm": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 8191}},
            },
            # Date-ish fields that often contain free-form or fuzzy text (e.g. "1656-1677?" or
            # "2021-08-31 to *"). We index them as keywords so Elasticsearch never tries to parse
            # them as strict dates.
            "dct_temporal_sm": {
                "type": "keyword",
                "normalizer": "lowercase",
                "ignore_above": 8191,
            },
            "dct_issued_s": {
                "type": "keyword",
                "normalizer": "lowercase",
                "ignore_above": 8191,
            },
            "gbl_daterange_drsim": {
                "type": "keyword",
                "normalizer": "lowercase",
                "ignore_above": 8191,
            },
            "locn_geometry": {
                "type": "geo_shape",
                "orientation": "counterclockwise",
                "coerce": True,
                "ignore_malformed": True,
            },
            "dcat_bbox": {
                "type": "geo_shape",
                "orientation": "counterclockwise",
                "coerce": True,
                "ignore_malformed": True,
            },
            "dcat_centroid": {"type": "geo_point", "ignore_malformed": True},
            "bbox_minx": {"type": "double"},
            "bbox_maxx": {"type": "double"},
            "bbox_miny": {"type": "double"},
            "bbox_maxy": {"type": "double"},
            "bbox_diagonal_km": {"type": "double"},
            "gbl_mdmodified_dt": {"type": "date", "ignore_malformed": True},
            # Legacy references blob retained for compatibility (disabled indexing)
            "dct_references_s": {"type": "object", "enabled": False},
            # BTAA-specific OGM Aardvark fields
            "b1g_code_s": {"type": "keyword"},
            "b1g_status_s": {"type": "keyword"},
            "b1g_dct_accrualMethod_s": {"type": "keyword"},
            "b1g_dct_accrualPeriodicity_s": {"type": "keyword"},
            "b1g_dateAccessioned_dt": {"type": "date", "ignore_malformed": True},
            "b1g_dateAccessioned_s": {"type": "date", "ignore_malformed": True},
            "b1g_dateRetired_s": {"type": "date", "ignore_malformed": True},
            "b1g_child_record_b": {"type": "boolean"},
            "b1g_dct_mediator_sm": {"type": "keyword"},
            "b1g_access_s": {"type": "object", "enabled": False},
            "b1g_image_ss": {"type": "keyword"},
            "b1g_geonames_sm": {"type": "keyword"},
            "b1g_publication_state_s": {"type": "keyword"},
            "b1g_language_sm": {"type": "keyword"},
            "b1g_creatorID_sm": {"type": "keyword"},
            "b1g_dct_conformsTo_sm": {"type": "keyword"},
            "b1g_dcat_spatialResolutionInMeters_sm": {"type": "keyword"},
            "b1g_geodcat_spatialResolutionAsText_sm": {
                "type": "keyword",
                "fields": {"text": {"type": "text"}},
            },
            "b1g_dct_provenanceStatement_sm": {"type": "keyword"},
            "b1g_adminTags_sm": {"type": "keyword", "ignore_above": 256},
            "summary": {
                "type": "text",
                "fields": {
                    "keyword": {
                        "type": "keyword",
                        "normalizer": "lowercase",
                        "ignore_above": 8191,
                    }
                },
            },
            # Spatial facet fields for faceting
            "geo_global": {"type": "boolean"},
            "geo_country": {"type": "keyword"},
            "geo_region": {"type": "keyword"},
            "geo_extent": {"type": "keyword"},
            "geo_extent_state": {"type": "keyword"},
            "extent_release": {"type": "keyword"},
            "extent_classifier_version": {"type": "keyword"},
            "geo_extent_state_labels": {
                "type": "nested",
                "properties": {
                    "id": {"type": "keyword"},
                    "name": {"type": "keyword"},
                },
            },
            "geo_county": {"type": "keyword"},
            # H3 pyramid for hex map (res 2–8)
            "h3_res2": {"type": "keyword"},
            "h3_res3": {"type": "keyword"},
            "h3_res4": {"type": "keyword"},
            "h3_res5": {"type": "keyword"},
            "h3_res6": {"type": "keyword"},
            "h3_res7": {"type": "keyword"},
            "h3_res8": {"type": "keyword"},
            "geo_or_near_global": {"type": "boolean"},
            "suggest": {
                "type": "completion",
                "analyzer": "simple",
                "preserve_separators": True,
                "preserve_position_increments": True,
                "max_input_length": 50,
            },
        }
    },
    "settings": {
        "index": {
            "number_of_shards": 1,
            "number_of_replicas": 0,  # 0 for single-node development clusters
            "analysis": {
                "normalizer": {
                    "lowercase": {"type": "custom", "char_filter": [], "filter": ["lowercase"]}
                }
            },
        }
    },
}


# Preserve original text/keyword mappings; new fields require a full source reindex.

INDEX_MAPPING["mappings"]["_meta"] = {
    "search_relevance": "v2",
    "search_relevance_ready": False,
}
_properties = INDEX_MAPPING["mappings"]["properties"]
_properties["collection_titles"] = {"type": "text"}
_properties[KEYWORD_METADATA_FIELD] = {"type": "text"}
_properties[LANGUAGE_TERMS_FIELD] = {
    "type": "keyword",
    "normalizer": "lowercase",
    "ignore_above": 8191,
    "copy_to": KEYWORD_METADATA_FIELD,
}
for _field in KEYWORD_METADATA_SOURCES:
    # Fields formerly mapped dynamically as strings retain their keyword facet.
    _properties.setdefault(
        _field, {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 256}}}
    )["copy_to"] = KEYWORD_METADATA_FIELD

for _field in SEARCH_FIELD_WEIGHTS:
    _properties[_field].setdefault("fields", {})["search_en"] = {
        "type": "text",
        "analyzer": "catalog_english",
        "search_analyzer": "catalog_english",
    }
INDEX_MAPPING["settings"]["index"]["analysis"].update(
    {
        "filter": {
            "catalog_possessive": {"type": "stemmer", "language": "possessive_english"},
            "catalog_stop": {"type": "stop", "stopwords": "_english_"},
            "catalog_stemmer": {"type": "stemmer", "language": "light_english"},
        },
        "analyzer": {
            "catalog_english": {
                "type": "custom",
                "tokenizer": "standard",
                "filter": ["catalog_possessive", "lowercase", "catalog_stop", "catalog_stemmer"],
            }
        },
    }
)
