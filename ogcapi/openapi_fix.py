"""Corrections applied to the OpenAPI document pygeoapi generates (``ogc_config``).

* ``$ref`` URLs: pygeoapi joins the OGC schema URL with a path-join that yields a
  backslash on Windows (``https://schemas.opengis.net\\ogcapi/...``), which is not
  a URL. Normalised to ``/``.
* Security: the write processes and the job endpoints need a staff session (and
  ``X-CSRFToken`` on writes) or a staff bearer token; nothing said so (NL API Strategie 3.6).
* ``API-Version`` response header, sent on every answer, is documented once in
  ``components.headers`` and added to the inline responses.
* ``/TileMatrixSets`` (OGC API - Tiles, served by ``ogcapi/urls.py``) was missing.

Pure functions over the dict: no pygeoapi import, same input gives the same output.
"""

API_VERSION_HEADER = 'API-Version'
SESSION_SCHEME = 'sessionCookie'
CSRF_SCHEME = 'csrfToken'
BEARER_SCHEME = 'bearerAuth'

_EXECUTION = '/processes/{}/execution'
_JOB_PATHS = ('/jobs', '/jobs/{jobId}', '/jobs/{jobId}/results')


def fix_refs(node):
    """Replace backslashes in URL-valued ``$ref`` strings, in place; returns the number fixed."""
    fixed = 0
    if isinstance(node, dict):
        for key, value in node.items():
            if key == '$ref' and isinstance(value, str) and value.startswith('http') and '\\' in value:
                node[key] = value.replace('\\', '/')
                fixed += 1
            else:
                fixed += fix_refs(value)
    elif isinstance(node, list):
        for item in node:
            fixed += fix_refs(item)
    return fixed


def _add_security(oas, write_process_ids):
    components = oas.setdefault('components', {})
    components.setdefault('securitySchemes', {}).update({
        SESSION_SCHEME: {'type': 'apiKey', 'in': 'cookie', 'name': 'sessionid',
                         'description': 'Django session login of a staff account (/accounts/login/).'},
        CSRF_SCHEME: {'type': 'apiKey', 'in': 'header', 'name': 'X-CSRFToken',
                      'description': 'CSRF token (cookie csrftoken); required with the session on writes.'},
        BEARER_SCHEME: {'type': 'http', 'scheme': 'bearer',
                        'description': 'Token of a staff user for scripts (manage.py ogc_token create); '
                                       'header only, never in the URL. No CSRF token needed.'},
    })
    # Alternatives (OR): a staff session (+ CSRF on writes) or a staff bearer token.
    read = [{SESSION_SCHEME: []}, {BEARER_SCHEME: []}]
    write = [{SESSION_SCHEME: [], CSRF_SCHEME: []}, {BEARER_SCHEME: []}]
    paths = oas.get('paths', {})
    for pid in sorted(write_process_ids):
        operation = paths.get(_EXECUTION.format(pid), {}).get('post')
        if operation is not None:
            operation['security'] = write
    for path in _JOB_PATHS:
        for method, operation in paths.get(path, {}).items():
            if method in ('get', 'head'):
                operation['security'] = read
            elif method == 'delete':
                operation['security'] = write


def _add_version_header(oas):
    components = oas.setdefault('components', {})
    components.setdefault('headers', {})[API_VERSION_HEADER] = {
        'description': 'Version of this API (semantic version; the major version is in the URL, /v1).',
        'schema': {'type': 'string', 'example': oas.get('info', {}).get('version', '1.0.0')},
    }
    ref = {'$ref': f'#/components/headers/{API_VERSION_HEADER}'}
    for item in oas.get('paths', {}).values():
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            for response in (operation.get('responses') or {}).values():
                if isinstance(response, dict) and '$ref' not in response:
                    response.setdefault('headers', {})[API_VERSION_HEADER] = ref


def _add_tile_matrix_sets(oas):
    paths = oas.setdefault('paths', {})
    if '/TileMatrixSets' in paths:
        return
    ok = {'description': 'successful operation'}
    not_found = {'description': 'unknown tile matrix set'}
    paths['/TileMatrixSets'] = {'get': {
        'summary': 'List the tile matrix sets of the vector tiles', 'operationId': 'getTileMatrixSets',
        'tags': ['tiles'], 'responses': {'200': dict(ok)}}}
    paths['/TileMatrixSets/{tileMatrixSetId}'] = {'get': {
        'summary': 'Get one tile matrix set definition', 'operationId': 'getTileMatrixSet', 'tags': ['tiles'],
        'parameters': [{'name': 'tileMatrixSetId', 'in': 'path', 'required': True,
                        'schema': {'type': 'string', 'enum': ['WebMercatorQuad', 'WorldCRS84Quad']}}],
        'responses': {'200': dict(ok), '404': dict(not_found)}}}


def apply(oas, write_process_ids):
    """Fix ``oas`` in place and return it."""
    fix_refs(oas)
    _add_security(oas, write_process_ids)
    _add_tile_matrix_sets(oas)
    _add_version_header(oas)
    return oas
