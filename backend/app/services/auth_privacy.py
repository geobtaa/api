"""Keep authentication query parameters out of Uvicorn access records."""

import logging


class AuthAccessLogFilter(logging.Filter):
    def filter(self, record):
        # Uvicorn's access record: client, method, full_path, HTTP version, status.
        if isinstance(record.args, tuple) and len(record.args) == 5:
            args = list(record.args)
            if isinstance(args[2], str) and args[2].startswith("/api/v1/auth/"):
                args[2] = args[2].split("?", 1)[0]
                record.args = tuple(args)
        return True


def install_auth_log_filter():
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, AuthAccessLogFilter) for item in logger.filters):
        logger.addFilter(AuthAccessLogFilter())
