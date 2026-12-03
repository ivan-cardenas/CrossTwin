"""Stable OGC collection ids, shared by Features, Records and Processes.

A collection id is the registry key (``builtup.Building``) lower-cased with the
dot replaced by a dash (``builtup-building``). Never change this mapping: the
ids are part of the published API and of every Record that links to them.
"""

# Registry keys whose tables are too large for an exact ``numberMatched`` count
# on every request (pygeoapi ``count: false``). A fixed list, not table
# statistics, so the generated config is reproducible.
LARGE_COLLECTIONS = frozenset({
    'builtup.Building',
    'builtup.NetworkEdge',
    'builtup.Property',
})


def collection_id(registry_key):
    """``'builtup.Building'`` -> ``'builtup-building'``."""
    return registry_key.replace('.', '-').lower()


def registry_key(collection_id_, registry):
    """Inverse of :func:`collection_id` against a registry; ``None`` if unknown."""
    for key in registry:
        if collection_id(key) == collection_id_:
            return key
    return None
