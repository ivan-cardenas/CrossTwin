"""Staff-only write processes (OGC API - Processes, async).

Each one calls the same function as the map tool or card it mirrors (the
``*_payload`` / ``create_run`` / ``recalculate_run`` helpers of the views), so the
HTTP views and the OGC API cannot drift. They store results, so they are listed
in ``ogcapi.processes.WRITE_PROCESS_IDS``: ``ogcapi.auth`` only lets a logged-in
staff user (with a CSRF token) submit them, and the job manager runs them as
jobs (inputs, process version and submitter recorded in ``ogcapi.Job``).
Bulk writes keep using ``importer/batching.py::deferred_cascades()`` inside the
called functions, exactly as when started from the map.
"""
from ogcapi.processes.base import CrossTwinProcessor, json_output, literal, process_metadata

ASYNC = ('async-execute',)

BBOX_SCHEMA = {'type': 'array', 'minItems': 4, 'maxItems': 4, 'items': {'type': 'number'}}


def bbox_text(bbox):
    """OGC API bbox [west, south, east, north] -> the views' 'w,s,e,n' string."""
    return ','.join(repr(float(v)) for v in bbox)


def bbox_input(what):
    return literal('Bounding box', f'West, south, east, north in degrees (CRS84) of the area to {what}.',
                   BBOX_SCHEMA, required=True)


def form_data(inputs, **renamed):
    """The inputs as the views' form fields: bbox as text, booleans as '1'/'0'."""
    data = {}
    for name, value in inputs.items():
        if name == 'bbox':
            value = bbox_text(value)
        elif isinstance(value, bool):
            value = '1' if value else '0'
        data[renamed.get(name, name)] = value
    return data


class WriteProcessor(CrossTwinProcessor):
    job_id = None

    def set_job_id(self, job_id):
        self.job_id = job_id


class SkyViewFactor(WriteProcessor):
    metadata_def = process_metadata(
        'sky-view-factor', 'Sky view factor',
        'Calculates and stores the sky view factor raster of an area from the digital surface model '
        '(the map\'s SVF tool). Staff only; runs as a job.',
        ['sky view factor', 'raster', 'urban heat'],
        {'bbox': bbox_input('calculate'),
         'radius': literal('Radius (m)', 'Search radius around each cell.', {'type': 'number', 'minimum': 5, 'maximum': 300}),
         'resolution': literal('Resolution (m)', "Cell size; the DSM's own cell size when absent.",
                               {'type': 'number', 'minimum': 0.25, 'maximum': 50})},
        {'result': json_output('Result', 'The stored raster (model, id, map layer entry), grid and statistics.')},
        {'inputs': {'bbox': [6.84, 52.21, 6.86, 52.23], 'radius': 100}}, job_control=ASYNC)

    def compute(self, inputs):
        from physicalEnv.views import svf_calculate_payload
        return {'result': svf_calculate_payload(form_data(inputs))}


class LandSurfaceTemperature(WriteProcessor):
    metadata_def = process_metadata(
        'land-surface-temperature', 'Land surface temperature',
        'Calculates and stores a land surface temperature raster of an area from a Landsat scene '
        '(Statistical Mono-Window algorithm; the map\'s LST tool). Staff only; runs as a job.',
        ['land surface temperature', 'Landsat', 'raster', 'urban heat'],
        {'bbox': bbox_input('calculate'),
         'sensor': literal('Sensor', 'Landsat sensor (default L9).', {'type': 'string', 'enum': ['L8', 'L9']}),
         'resolution': literal('Resolution (m)', 'Cell size (default 30).', {'type': 'number', 'minimum': 10, 'maximum': 1000}),
         'from': literal('From', 'Start of the scene search window (YYYY-MM-DD).', {'type': 'string', 'format': 'date'}),
         'to': literal('To', 'End of the scene search window (YYYY-MM-DD).', {'type': 'string', 'format': 'date'}),
         'scene': literal('Scene', 'A specific scene id instead of the clearest in the window.', {'type': 'string'}),
         'use_ndvi': literal('Use NDVI', 'Correct the emissivity with a stored NDVI layer (default true).',
                             {'type': 'boolean', 'default': True})},
        {'result': json_output('Result', 'The stored raster (model, id, map layer entry), scene, grid and statistics.')},
        {'inputs': {'bbox': [6.84, 52.21, 6.86, 52.23], 'sensor': 'L9', 'from': '2025-07-01', 'to': '2025-08-31'}},
        job_control=ASYNC)

    def compute(self, inputs):
        from urban_heat.lst.views import lst_calculate_payload
        return {'result': lst_calculate_payload(form_data(inputs))}


class ThermalComfort(WriteProcessor):
    metadata_def = process_metadata(
        'thermal-comfort', 'Thermal comfort (SOLWEIG)',
        'Runs SOLWEIG for an area and hour and stores the mean radiant temperature, UTCI, PET and WBGT '
        "rasters (the map's Thermal Comfort tool). Staff only; runs as a job and needs the solweig extra.",
        ['thermal comfort', 'SOLWEIG', 'UTCI', 'PET', 'urban heat'],
        {'bbox': bbox_input('analyse'),
         'datetime': literal('Hour', 'The analysed hour, ISO 8601 (local time when no offset).', {'type': 'string'}, required=True),
         'resolution': literal('Resolution (m)', 'Cell size in metres.', {'type': 'number', 'minimum': 1, 'maximum': 50}),
         'ta_c': literal('Air temperature (degC)', 'Air temperature.', {'type': 'number', 'minimum': -40, 'maximum': 50}, required=True),
         'rh_pct': literal('Relative humidity (%)', 'Relative humidity.', {'type': 'number', 'minimum': 0, 'maximum': 100}, required=True),
         'wind_ms': literal('Wind speed (m/s)', 'Wind speed.', {'type': 'number', 'minimum': 0, 'maximum': 40}, required=True),
         'kdown_wm2': literal('Shortwave radiation (W/m2)', 'Incoming shortwave radiation.',
                              {'type': 'number', 'minimum': 0, 'maximum': 1400}, required=True),
         'wind_dir_deg': literal('Wind direction (deg)', 'Optional.', {'type': 'number', 'minimum': -999, 'maximum': 360}),
         'pressure_kpa': literal('Pressure (kPa)', 'Default 101.3.', {'type': 'number', 'minimum': 85, 'maximum': 110}),
         'tmax_c': literal('Day maximum (degC)', 'For the urban heat island in PET (optional).', {'type': 'number', 'minimum': -40, 'maximum': 50}),
         'tmin_c': literal('Day minimum (degC)', 'For the urban heat island in PET (optional).', {'type': 'number', 'minimum': -40, 'maximum': 50}),
         'kdown_day_wm2': literal('Day shortwave (W/m2)', 'Optional.', {'type': 'number', 'minimum': 0, 'maximum': 1400}),
         'wind_day_ms': literal('Day wind (m/s)', 'Optional.', {'type': 'number', 'minimum': 0, 'maximum': 40}),
         'source': literal('Met source', 'Label stored with the run (default "manual").', {'type': 'string', 'maxLength': 60}),
         'person': literal('Person', 'The person PET is felt by: preset, activity, met, position, garments, clo, age, '
                           'sex, weight, height (the PET reference person when absent).', {'type': 'object'})},
        {'result': json_output('Result', 'The run (status, inputs, statistics) with its stored raster layers.')},
        {'inputs': {'bbox': [6.84, 52.21, 6.85, 52.22], 'datetime': '2025-07-20T14:00:00', 'ta_c': 33, 'rh_pct': 40,
                    'wind_ms': 2, 'kdown_wm2': 800}}, job_control=ASYNC)

    def compute(self, inputs):
        from urban_heat.solweig import pipeline
        from urban_heat.solweig.views import INSTALL_HINT, _run_json, create_run

        if not pipeline.solweig_available():
            raise RuntimeError(INSTALL_HINT)
        data = form_data({k: v for k, v in inputs.items() if k != 'person'})
        for name, value in (inputs.get('person') or {}).items():
            data[f'person_{name}'] = value
        run = create_run(data, job_id=self.job_id)
        pipeline.execute(run.pk)      # blocking, in this job's thread (the map starts the same function in its own)
        run.refresh_from_db()
        if run.status != 'done':
            raise RuntimeError(run.message or f'The run ended {run.status}.')
        return {'result': _run_json(run)}


class DegreeOfUrbanisation(WriteProcessor):
    metadata_def = process_metadata(
        'degree-of-urbanisation', 'Degree of Urbanisation',
        "Rebuilds the Degree of Urbanisation grid and the cities' urbanisation rate from the stored "
        "population (the map's Degree of Urbanisation card). Staff only; runs as a job.",
        ['degree of urbanisation', 'population', 'built-up'],
        {}, {'result': json_output('Result', 'The card state after the rebuild, with the per-year summary.')},
        {'inputs': {}}, job_control=ASYNC)

    def compute(self, inputs):
        from builtup.views_degurba import degurba_calculate_payload
        data = degurba_calculate_payload()
        if data is None:
            raise RuntimeError('The calculation failed; see the server log.')
        return {'result': data}


class NetworkAccessibility(WriteProcessor):
    metadata_def = process_metadata(
        'network-accessibility', 'Network accessibility',
        'Recomputes the walk and bike accessibility score of every building over the stored street network '
        '(the map\'s Accessibility card). Needs the OpenStreetMap network imported. Staff only; runs as a job.',
        ['accessibility', 'network', 'walk', 'bike', '15-minute city'],
        {}, {'result': json_output('Result', 'The card state after the calculation, with the rows written.')},
        {'inputs': {}}, job_control=ASYNC)

    def compute(self, inputs):
        from builtup.views_accessibility import accessibility_calculate_payload
        return {'result': accessibility_calculate_payload()}


class PriceModelFit(WriteProcessor):
    metadata_def = process_metadata(
        'price-model-fit', 'Price model fit',
        'Fits the hedonic price model on the newest WOZ year, makes it the active fit and reprices the '
        'dwellings. Staff only; runs as a job.',
        ['housing', 'price model', 'hedonic', 'WOZ'],
        {'mode': literal('Mode', "'exploratory' fits without controls and a small minimum and stores the fit "
                         "without applying it (default: standard).", {'type': 'string', 'enum': ['standard', 'exploratory']})},
        {'result': json_output('Result', 'Summary of the fit: sample size, R2, spatial diagnostics, terms kept.')},
        {'inputs': {'mode': 'standard'}}, job_control=ASYNC)

    def compute(self, inputs):
        from housing.views import price_model_fit_summary
        return {'result': price_model_fit_summary(exploratory=inputs.get('mode') == 'exploratory')}


class PriceModelReprice(WriteProcessor):
    metadata_def = process_metadata(
        'price-model-reprice', 'Price model reprice',
        'Reprices every dwelling with the active price model, for example after a new WOZ year was imported. '
        'Staff only; runs as a job.',
        ['housing', 'price model'],
        {}, {'result': json_output('Result', 'Summary of the active fit and the number of dwellings repriced.')},
        {'inputs': {}}, job_control=ASYNC)

    def compute(self, inputs):
        from housing.views import price_model_reprice_summary
        return {'result': price_model_reprice_summary()}


class ClimateRunRecalculate(WriteProcessor):
    metadata_def = process_metadata(
        'climate-run-recalculate', 'Climate run recalculation',
        "Re-saves a stored climate scenario run so every receiver recomputes its results from today's data "
        '(not the heat model). Staff only; runs as a job.',
        ['climate', 'scenario', 'KNMI23'],
        {'run_id': literal('Run', 'Id of the climate scenario run.', {'type': 'integer', 'minimum': 1}, required=True)},
        {'result': json_output('Result', 'The run id and the time of the recalculation.')},
        {'inputs': {'run_id': 1}}, job_control=ASYNC)

    def compute(self, inputs):
        from mainMap.views_climate import recalculate_run
        from weather.models import ClimateScenarioRun

        try:
            run = ClimateScenarioRun.objects.get(pk=inputs['run_id'])
        except ClimateScenarioRun.DoesNotExist:
            raise ValueError(f"No climate run {inputs['run_id']}")
        recalculate_run(run)
        return {'result': {'id': run.pk, 'recalculated': run.recalculated}}
