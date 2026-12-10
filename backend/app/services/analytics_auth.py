"""Analytics permission adapter for the shared application identity service."""

from app.services.application_auth import require_permission

require_analytics_session = require_permission("analytics:view")
