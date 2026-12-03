"""Neighbourhood-preview process: the generator's what-if for an outline (nothing is stored)."""
from ogcapi.processes.base import CrossTwinProcessor, json_output, literal, process_metadata

OUTLINE_SCHEMA = {'type': 'object', 'required': ['type', 'coordinates'],
                  'properties': {'type': {'enum': ['Polygon', 'MultiPolygon']}, 'coordinates': {'type': 'array'}}}


class NeighbourhoodPreview(CrossTwinProcessor):
    metadata_def = process_metadata(
        'neighbourhood-preview', 'Neighbourhood preview',
        'What-if of the neighbourhood generator: the site check, the generated layout on the buildable part of '
        'an outline, its metrics and the regulation findings. Writes nothing; committing a layout is a separate, '
        'staff-only step in the map.',
        ['housing', 'generator', 'neighbourhood', 'what-if'],
        {'outline': literal('Outline', 'GeoJSON Polygon or MultiPolygon in WGS84 (CRS84) of the site.',
                            OUTLINE_SCHEMA, required=True),
         'params': literal('Generator parameters', 'Overrides of the layout parameters (defaults when absent).',
                           {'type': 'object'})},
        {'preview': json_output('Preview', 'Layout FeatureCollection, metrics, parameters, site check and regulations.')},
        {'inputs': {'outline': {'type': 'Polygon', 'coordinates': [[[6.85, 52.21], [6.86, 52.21], [6.86, 52.22],
                                                                   [6.85, 52.22], [6.85, 52.21]]]}}})

    @classmethod
    def documented_functions(cls):
        from builtup.views_generator import compute_preview
        return [compute_preview]

    def compute(self, inputs):
        from builtup.views_generator import compute_preview

        return {'preview': compute_preview({'outline': inputs['outline'], 'params': inputs.get('params')})}
