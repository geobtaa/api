# Resource construction contracts

The schema and 27 Distribution vocabulary entries are copied from the clean
companion `data-api` checkout at `1cabc73851220926a9359b5e549bf30d2710cb12`:

- `mkdocs/docs/v1/ld/schemas/ogm-aardvark-btaa.schema.json`
- `backend/db/migrations/create_distribution_types_table.py`
- Resource columns in `app/resources/models.py` derive from `backend/db/models.py`.

Upstream schema SHA-256: `c9ba3911d5b58905de4696ee260af1172fe8b117c39759afc8469f415b6ec7e3`.
The vendored JSON normalizes trailing whitespace. The local construction migration retains the 84 named compatibility columns,
adds administrative identity/control columns, and freezes the Distribution
vocabulary including its noncontiguous IDs. It is a fresh local schema based on
source declarations, not a reconciled migration of the existing production
catalog. DEC-005 remains the authority for production types, constraints,
triggers, downstream envelopes, and before/after reconciliation.

Draft import validates input types against these Resource columns and reports
missing [GEOMG publication fields](../../../docs/backend/geomg_publication.md#required-metadata)
and enum differences. The frozen schema includes legacy administrative fields,
Provider, License and B1G Language in its required list. GEOMG excludes these
from publication checks in `app/resources/validation.py`. It is not a complete
JSON Schema/publication validator. Incomplete legacy metadata may be saved as a
draft with evidence; it is not certified for public delivery.

## Standard Resource CSV

[`resource_csv.json`](resource_csv.json) is the GEOMG export schema. Its
ordered fields form an independent check on the output of the Resource
profile and PostgreSQL exporter. A field with a `separator` contains a list
of the stated type. A required field must have a value in every data row.
All headers are present even in an empty export.

Run the [local validator](../../../docs/backend/geomg_publication.md#validate-a-resource-csv-export)
on a downloaded CSV. The tests also check the format against generated
templates and exports. This schema does not set publication requirements.
