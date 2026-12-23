"""
Utility functions for VOD proxy operations.
"""

import logging
from django.http import HttpResponse

from dispatcharr.log_redaction import redact_text
from dispatcharr.utils import get_client_ip

logger = logging.getLogger(__name__)

# Stored in place of a client address or user agent the request did not carry.
# Two such requests are not the same client, so session matching never treats
# this value as an identity.
UNKNOWN_CLIENT = "unknown"


def vod_error_response(error, prefix="Streaming error"):
    """Return diagnostic details with known credential patterns masked."""
    return HttpResponse(
        f"{prefix}: {redact_text(str(error))}", status=500, content_type="text/plain"
    )


def get_client_info(request):
    """
    Extract client IP and User-Agent from request.

    Args:
        request: Django HttpRequest object

    Returns:
        tuple: (client_ip, user_agent), each ``UNKNOWN_CLIENT`` when missing
    """
    client_ip = get_client_ip(request) or UNKNOWN_CLIENT
    user_agent = request.META.get("HTTP_USER_AGENT", UNKNOWN_CLIENT)

    return client_ip, user_agent
