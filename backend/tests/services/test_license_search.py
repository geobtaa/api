from app.services.license_search import license_search_labels


def test_equivalent_urls_yield_one_search_label():
    assert license_search_labels(
        [
            "http://www.opendefinition.org/licenses/cc-by-sa",
            "https://creativecommons.org/licenses/by-sa/4.0/legalcode",
            "https://opendatacommons.org/licenses/odbl/1-0/",
        ]
    ) == [
        "Creative Commons Attribution ShareAlike (CC BY-SA)",
        "Open Data Commons Open Database License (ODbL)",
    ]


def test_public_domain_mark_is_distinct_from_dedication():
    assert license_search_labels("https://creativecommons.org/publicdomain/mark/1.0/") == [
        "Creative Commons Public Domain Mark"
    ]


def test_unknown_or_malformed_values_get_no_inferred_label():
    assert (
        license_search_labels(
            [
                "https://creativecommons.org.example/licenses/by/4.0/",
                "https://example.org/licenses/cc-zero",
                "https://opendefinition.org/licenses/unknown",
                "http://[invalid",
                "License unspecified",
                None,
            ]
        )
        == []
    )
