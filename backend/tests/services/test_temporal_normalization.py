import pytest

from app.services.temporal_normalization import coverage_year_ranges


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("[1940 TO 1960]", [{"gte": 1940, "lte": 1960}]),
        ("1940-1960", [{"gte": 1940, "lte": 1960}]),
        ("2023-08-31 to *", [{"gte": 2023}]),
        ("[* TO 1850]", [{"lte": 1850}]),
        ("[* TO *]", [{}]),
        ("[1940-01-01T00:00:00Z TO 1960-12-31T23:59:59Z]", [{"gte": 1940, "lte": 1960}]),
        ("[2000-02-29T13:59Z TO 2000-02-29T13]", [{"gte": 2000, "lte": 2000}]),
        ("[* TO 2000-02-29T13:59:00.001Z]", [{"lte": 2000}]),
        ("1867", [{"gte": 1867, "lte": 1867}]),
        ("2000-02-29", [{"gte": 2000, "lte": 2000}]),
        (
            ["1910-1920", "unknown", "[1940 TO 1950]"],
            [
                {"gte": 1910, "lte": 1920},
                {"gte": 1940, "lte": 1950},
            ],
        ),
        (
            [
                None,
                "1960-1940",
                "[1950 TO 1960",
                "ca. 1950",
                "2001-02-29",
                "2020-13",
                "1940-01-01T24:00:00Z",
                "[1940-01-01T01:00:00Z TO 1940-01-01T00:59:59Z]",
                "[1940-01-01T00:00:00.001Z TO 1940-01-01T00:00:00Z]",
                "[2000-12 TO 2000-01]",
                "*",
            ],
            [],
        ),
    ],
)
def test_coverage_year_ranges(source, expected):
    assert coverage_year_ranges(source) == expected
