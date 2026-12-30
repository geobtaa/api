"""Format checks for generated standard CSVs are deliberately stricter than intake."""

import io
import subprocess
import sys

import pytest
from test_resource_csv import document

from app.resources import csv_schema
from app.resources.csv_schema import SCHEMA, validate_export
from app.resources.profile import EDITABLE, PROFILE, SPECIAL

HEADINGS = [field["name"] for field in SCHEMA["fields"]]


def test_schema_matches_profile_labels_order_and_repeatability():
    exported = [field for name, field in PROFILE.items() if name in EDITABLE | SPECIAL]
    assert HEADINGS == [field["label"] for field in exported] + ["CSV Encoding"]
    assert len(HEADINGS) == len(set(HEADINGS))
    for field, column in zip(exported, SCHEMA["fields"][:-1], strict=True):
        assert column.get("separator") == ("|" if field["multiple"] else None)
        expected_type = {
            "Boolean": "boolean",
            "Array of integers": "integer",
            "Date": "datetime",
        }.get(field["data_type"], "string")
        assert column["type"] == expected_type


def export_row(**values):
    row = {"ID": "map-1", "Publication State": "draft", "CSV Encoding": "geomg-v2", **values}
    return [row.get(label, "") for label in HEADINGS]


@pytest.mark.parametrize(
    "label,value",
    [
        ("ID", " "),
        ("CSV Encoding", "geomg-v1"),
        ("Publication State", "unknown"),
        ("Title", "=1+1"),
        ("Title", "-74,40,-73,41"),
        ("Bounding Box", "'-74,40,-73,41"),
        ("Bounding Box", "-74,40,-73,41+1"),
        ("Centroid", "-1+2,3"),
        ("Description", r"\0"),
        ("Resource Class", '["Maps","Datasets"]'),
        ("Description", "A||B"),
        ("Subject", '"unclosed'),
        ("Index Year", "1898|not a year"),
        ("Georeferenced", "yes"),
        ("Date Accessioned", "2026-02-30"),
    ],
)
def test_reports_first_invalid_row_and_field(label, value):
    source = document(HEADINGS, export_row(), export_row(**{label: value}))
    with pytest.raises(ValueError, match=f"Row 2, {label}:"):
        validate_export(io.StringIO(source))


def test_wrong_columns_and_malformed_rows():
    technical = ["dct_title_s" if name == "Title" else name for name in HEADINGS]
    for source, error in [
        ("ID,Title\n", "Header: expected"),
        (document(technical), "expected 'Title'"),
        (document(HEADINGS[::-1]), "expected 'ID'"),
        (document(HEADINGS, ["map"]), "Row 1: expected"),
        (document(HEADINGS) + '"unclosed', "malformed CSV"),
    ]:
        with pytest.raises(ValueError, match=error):
            validate_export(io.StringIO(source))


def test_validate_download_from_command_line(tmp_path):
    download = tmp_path / "resources.csv"
    command = [sys.executable, csv_schema.__file__, str(download)]
    download.write_text(document(HEADINGS, export_row(Description='"A|B"|"C"')), encoding="utf-8")
    valid = subprocess.run(command, check=True, capture_output=True, text=True)
    assert "Valid GEOMG Resource CSV" in valid.stdout
    download.write_text(document(HEADINGS, export_row(ID="")), encoding="utf-8")
    invalid = subprocess.run(command, capture_output=True, text=True)
    assert invalid.returncode == 1
    assert "Row 1, ID: missing required value" in invalid.stderr
