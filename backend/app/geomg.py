"""Release switch for the integrated GEOMG v2 alpha."""

import os


def geomg_v2_enabled() -> bool:
    return os.getenv("KAMAL_DEST") == "dev2" and os.getenv("GEOMG_V2_ENABLED") == "true"
