"""OGC API Records catalogue (DCAT-AP-NL properties) of what CrossTwin publishes.

One GeoJSON record per feature collection, raster layer and cited rule or
literature source (processes are added in Phase 3/4). Pure functions: no
pygeoapi import, so they are cheap to test; ``ogc_config`` writes the result to
``catalogue.tinydb`` and registers it as the ``catalogue`` collection.

The sources come from the same places as ``docs/DATA_SOURCES.md``
(``importer/external_catalog.py``, ``core/data_sources.py``,
``tools/data_sources.py::_endpoint``), so catalogue and document cannot drift.
"""
import re

from ogcapi import naming

CATALOGUE_ID = 'catalogue'

# Records Part 1 core + the Dutch DCAT application profile (same pair as the
# NLDT AppStore sample record public/rain-mobility.json).
RECORD_CORE = 'http://www.opengis.net/spec/ogcapi-records-1/1.0/req/record-core'
DCAT_AP_NL = 'http://modellen.geostandaarden.nl/dcat-ap-nl/'
CONFORMS_TO = [RECORD_CORE, DCAT_AP_NL]

THEME_SCHEME = 'urn:crosstwin:app'


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')


def bbox_polygon(bbox):
    """GeoJSON Polygon of a [west, south, east, north] bbox (None for no bbox)."""
    if not bbox or len(bbox) != 4:
        return None
    w, s, e, n = bbox
    return {'type': 'Polygon', 'coordinates': [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def sources_by_model(catalog, endpoint):
    """{registry key: [endpoint strings]} of the importer datasets that fill each model."""
    out = {}
    for entry in catalog:
        target = entry.get('target_model')
        if target:
            out.setdefault(target, []).append(endpoint(entry))
    return {key: sorted(set(v)) for key, v in out.items()}


def anytext(*parts):
    """pygeoapi's free-text field (``q=``); the provider only fills it on ``create``, not for records written directly."""
    return ' '.join(str(p) for p in parts if p)


def _dataset_properties(title, description, keywords, app, key, license_info, publisher, modified, derived):
    props = {
        'type': 'dataset',
        'title': title,
        'description': description,
        'keywords': keywords,
        'themes': [{'scheme': THEME_SCHEME, 'concepts': [{'id': app}]}],
        'language': {'code': 'en'},
        'license': license_info['name'],
        'externalIds': [{'scheme': 'crosstwin', 'value': key}],
        # DCAT-AP-NL (Dublin Core / DCAT / PROV-O terms)
        '_metadata-anytext': anytext(title, description, *keywords),
        'dct:title': title,
        'dct:description': description,
        'dct:license': license_info['url'],
        'dct:publisher': {'foaf:name': publisher['name'], 'foaf:homepage': publisher['url']},
        'dct:conformsTo': CONFORMS_TO,
        'prov:wasDerivedFrom': derived,
    }
    if modified:
        props['updated'] = modified
        props['dct:modified'] = modified
    return props


def dataset_record(cid, key, resource, base_url, defaults, derived, modified=None, kind='features', tiler_url=''):
    """Record of one feature collection (``kind='features'``) or raster layer (``'raster'``)."""
    title = resource['title']['en']
    description = resource['description']['en']
    app = key.split('.')[0]
    bbox = (resource.get('extents') or {}).get('spatial', {}).get('bbox')
    props = _dataset_properties(title, description, resource['keywords']['en'], app, key,
                                defaults['license'], defaults['publisher'], modified, derived)
    items = f'{base_url}/collections/{cid}/items'
    if kind == 'features':
        distribution = [{
            'dcat:accessURL': items, 'dct:format': 'application/geo+json',
            'dct:title': f'{title} (OGC API - Features)',
            'dct:conformsTo': 'http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core'}]
        links = [{'rel': 'data', 'type': 'application/geo+json', 'title': 'Features',
                  'href': items},
                 {'rel': 'describedby', 'type': 'application/json', 'title': 'Collection',
                  'href': f'{base_url}/collections/{cid}'}]
    else:
        # The COG tiles are served by TiTiler (tiler.py), whose tile matrix sets follow OGC API - Tiles.
        distribution, links = [], []
        if tiler_url:
            tms = f'{tiler_url}/tileMatrixSets'
            distribution = [{'dcat:accessURL': tms, 'dct:format': 'application/json',
                             'dct:title': f'{title} (tile matrix sets of the raster tiles)'}]
            links = [{'rel': 'http://www.opengis.net/def/rel/ogc/1.0/tiling-schemes', 'type': 'application/json',
                      'title': 'Tile matrix sets', 'href': tms}]
    props['dcat:distribution'] = distribution
    return {
        'id': cid,
        'type': 'Feature',
        'geometry': bbox_polygon(bbox),
        'conformsTo': CONFORMS_TO,
        'properties': props,
        'links': links,
    }


def reference_record(key, reference, used_by, defaults):
    """Record of a cited rule, standard or literature source (core/data_sources.py::REFERENCES)."""
    rid = f'source-{slug(key)}'
    props = {
        'type': 'reference',
        'title': key,
        'description': reference,
        'keywords': ['reference', 'method'],
        'language': {'code': 'en'},
        'externalIds': [{'scheme': 'crosstwin', 'value': f'reference:{key}'}],
        '_metadata-anytext': anytext(key, reference),
        'dct:title': key,
        'dct:description': reference,
        'dct:conformsTo': CONFORMS_TO,
        'dct:isReferencedBy': used_by,
        'dct:publisher': {'foaf:name': defaults['publisher']['name'],
                          'foaf:homepage': defaults['publisher']['url']},
    }
    return {'id': rid, 'type': 'Feature', 'geometry': None, 'conformsTo': CONFORMS_TO,
            'properties': props, 'links': []}


def dag_edges(*functions):
    """The ``DAG edges:`` lines of the functions' docstrings (the edge text as written, one entry per line)."""
    import inspect
    edges = []
    for fn in functions:
        lines = inspect.getdoc(fn).splitlines() if inspect.getdoc(fn) else []
        collecting = False
        for line in lines:
            if 'DAG edges:' in line:
                collecting, line = True, line.split('DAG edges:', 1)[1]
            elif not collecting or not line.strip():
                collecting = False
                continue
            if collecting and '->' in line:
                edge = line.strip()
                if edge not in edges:
                    edges.append(edge)
    return edges


def process_record(meta, edges, base_url, defaults):
    """Record of an OGC API process: its version (the method stamp), the equations document and DAG edges."""
    title, description = meta['title']['en'], meta['description']['en']
    pid = meta['id']
    props = {
        'type': 'process',
        'title': title,
        'description': description,
        'keywords': meta['keywords'],
        'themes': [{'scheme': THEME_SCHEME, 'concepts': [{'id': 'process'}]}],
        'language': {'code': 'en'},
        'license': defaults['license']['name'],
        'externalIds': [{'scheme': 'crosstwin', 'value': f'process:{pid}'}],
        '_metadata-anytext': anytext(title, description, *meta['keywords']),
        'dct:title': title,
        'dct:description': description,
        'dct:license': defaults['license']['url'],
        'dct:publisher': {'foaf:name': defaults['publisher']['name'], 'foaf:homepage': defaults['publisher']['url']},
        'dct:conformsTo': CONFORMS_TO + ['http://www.opengis.net/spec/ogcapi-processes-1/1.0/conf/core'],
        'dct:hasVersion': meta['version'],
        'dct:references': 'docs/functions_and_equations.tex',
        'crosstwin:dagEdges': edges,
        'crosstwin:jobControlOptions': meta['jobControlOptions'],
        'dcat:distribution': [{'dcat:accessURL': f'{base_url}/processes/{pid}', 'dct:format': 'application/json',
                               'dct:title': f'{title} (OGC API - Processes description)'}],
    }
    return {'id': f'process-{pid}', 'type': 'Feature', 'geometry': None, 'conformsTo': CONFORMS_TO,
            'properties': props,
            'links': [{'rel': 'describedby', 'type': 'application/json', 'title': 'Process description',
                       'href': f'{base_url}/processes/{pid}'},
                      {'rel': 'http://www.opengis.net/def/rel/ogc/1.0/execute', 'type': 'application/json',
                       'title': 'Execute', 'href': f'{base_url}/processes/{pid}/execution'}]}


def build_records(resources, keys, raster_models, base_url, defaults, catalog, endpoint, references,
                  modified_of=lambda key: None, processes=(), tiler_url=''):
    """
    All records, sorted by id (the file is reproducible).

    resources    {collection id: pygeoapi resource} written by ogc_config (feature collections)
    keys         {collection id: registry key} of those collections
    raster_models {registry key: model} of ``core.utils.RASTER_REGISTRY``
    defaults     {'license': {'name','url'}, 'publisher': {'name','url'}}
    catalog      importer catalog entries; ``endpoint`` renders one entry's source
    references   core.data_sources.REFERENCES rows (key, reference, used_by)
    modified_of  registry key -> ISO date string of the newest row, or None
    processes    [(process metadata, DAG edge lines)] of ogcapi.processes.PROCESSORS
    """
    derived = sources_by_model(catalog, endpoint)
    records = []
    for cid, resource in resources.items():
        if cid == CATALOGUE_ID or resource.get('type') != 'collection':
            continue
        key = keys[cid]
        records.append(dataset_record(cid, key, resource, base_url, defaults,
                                      derived.get(key, []), modified_of(key)))
    for key, model in raster_models.items():
        cid = naming.collection_id(key)
        title = str(model._meta.verbose_name_plural).capitalize()
        description = ' '.join((model.__doc__ or '').split('\n\n')[0].split()) or title
        resource = {'title': {'en': title}, 'description': {'en': description},
                    'keywords': {'en': [model._meta.app_label, model._meta.object_name]}}
        records.append(dataset_record(cid, key, resource, base_url, defaults,
                                      derived.get(key, []), modified_of(key), kind='raster', tiler_url=tiler_url))
    for key, reference, used_by in references:
        records.append(reference_record(key, reference, used_by, defaults))
    records.extend(process_record(meta, edges, base_url, defaults) for meta, edges in processes)
    return sorted(records, key=lambda r: r['id'])
