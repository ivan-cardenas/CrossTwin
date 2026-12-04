"""Announcing a deprecated part of /ogc/v1 (NL API Strategie 4, API-21).

Nothing is deprecated yet: ``DEPRECATIONS`` is empty. To retire an endpoint or a whole
major version, add an entry (policy: docs/API_CHANGELOG.md; the deprecation period is
6 months, never more than 1 year, at most two major versions live at once):

    Deprecation(pattern=r'^/collections/old-id(/.*)?$', sunset=date(2027, 6, 30),
                message='Use collection new-id.', successor='https://.../ogc/v1/collections/new-id')

Every response whose path matches then carries ``Warning: 299 <endpoint> "<text>"``
(API-21, which names only this header) and the machine-readable ``Sunset`` (RFC 8594),
plus ``Link: <successor>; rel="successor-version"`` when a successor is given.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime


@dataclass(frozen=True)
class Deprecation:
    pattern: str      # regex on the path relative to the API root, e.g. '^/collections/x(/.*)?$'
    sunset: object    # datetime.date the endpoint stops answering
    message: str
    successor: str = ''


DEPRECATIONS = ()


def headers_for(path, endpoint, deprecations=None):
    """Response headers announcing the first deprecation matching ``path`` ({} when none).

    ``endpoint`` is the absolute URL of the API including its version (the Warning's agent).
    """
    for item in DEPRECATIONS if deprecations is None else deprecations:
        if not re.match(item.pattern, path):
            continue
        text = f'{item.message} Removal on {item.sunset.isoformat()}.'.replace('\\', '\\\\').replace('"', '\\"')
        sunset = datetime(item.sunset.year, item.sunset.month, item.sunset.day, tzinfo=timezone.utc)
        headers = {'Warning': f'299 {endpoint} "{text}"', 'Sunset': format_datetime(sunset, usegmt=True)}
        if item.successor:
            headers['Link'] = f'<{item.successor}>; rel="successor-version"'
        return headers
    return {}
