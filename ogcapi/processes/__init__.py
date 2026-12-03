"""OGC API - Processes of CrossTwin (served by pygeoapi at /ogc/v1/processes).

PROCESSORS maps a process id to the dotted path of its processor class; the
``ogc_config`` command writes one ``type: process`` resource per entry, and the
Records catalogue gets one record per process. Add a process: write the class
(see docs/claude/ogc-api.md), register it here, rerun ``manage.py ogc_config``.

The read-only what-ifs call the same pure functions as the dashboards and never
write (DAG contract rule 8); the staff-only write processes (``WRITE_PROCESS_IDS``,
ogcapi/processes/write.py) call the same functions as the map's tools.
"""

PROCESSORS = {
    'watersupply-indicators': 'ogcapi.processes.indicators.WaterSupplyIndicators',
    'housing-indicators': 'ogcapi.processes.indicators.HousingIndicators',
    'urban-heat-indicators': 'ogcapi.processes.indicators.UrbanHeatIndicators',
    'builtup-indicators': 'ogcapi.processes.indicators.BuiltupIndicators',
    'climate-effects': 'ogcapi.processes.climate.ClimateEffects',
    'neighbourhood-preview': 'ogcapi.processes.neighbourhood.NeighbourhoodPreview',
    # staff-only writers (async jobs)
    'sky-view-factor': 'ogcapi.processes.write.SkyViewFactor',
    'land-surface-temperature': 'ogcapi.processes.write.LandSurfaceTemperature',
    'thermal-comfort': 'ogcapi.processes.write.ThermalComfort',
    'degree-of-urbanisation': 'ogcapi.processes.write.DegreeOfUrbanisation',
    'network-accessibility': 'ogcapi.processes.write.NetworkAccessibility',
    'price-model-fit': 'ogcapi.processes.write.PriceModelFit',
    'price-model-reprice': 'ogcapi.processes.write.PriceModelReprice',
    'climate-run-recalculate': 'ogcapi.processes.write.ClimateRunRecalculate',
}

# Processes that write to the database: staff only (ogcapi/auth.py), async jobs (ogcapi/manager.py).
WRITE_PROCESS_IDS = frozenset({
    'sky-view-factor', 'land-surface-temperature', 'thermal-comfort', 'degree-of-urbanisation',
    'network-accessibility', 'price-model-fit', 'price-model-reprice', 'climate-run-recalculate',
})
