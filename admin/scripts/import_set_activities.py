"""Import a prepared historical Set Activity CSV through the local administrative API."""

import argparse
import sys
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from local_admin_api import Api, ApiError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--cookie-file", type=Path)
    args = parser.parse_args()
    try:
        api = Api(args.api, args.cookie_file.read_text().strip() if args.cookie_file else None)
        source = args.csv.read_bytes().decode("utf-8-sig")
        key = uuid5(NAMESPACE_URL, "geomg:set-activities:csv:" + source)
        report = api.request("/activities/import", {"csv": source}, key)
        for error in report["errors"]:
            print(f"Row {error['row']}: {error['message']}", file=sys.stderr)
        count = report["imported"]
        print(f"Imported {count} {'activity' if count == 1 else 'activities'}.")
        return int(bool(report["errors"]))
    except (ApiError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
