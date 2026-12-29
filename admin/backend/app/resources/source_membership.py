"""A managing Set determines its Resources’ Source."""


def assertion_errors(record, source_id):
    """Reject conflicting explicit Source IDs for a Set."""
    if "source_id" in record and record["source_id"] != source_id:
        return [
            "source_id must match the managing Set's Source; change the managing Set to reassign"
        ]
    return []
