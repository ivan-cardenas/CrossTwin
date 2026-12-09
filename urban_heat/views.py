from django.shortcuts import render
from django.db.models import Avg

from administrative.admin_units import resolve_admin_unit
from .calculations.indicators import (
    calculate_vegetation_coverage,
    calculate_urban_morphology,
    get_thermal_indices,
    classify_pet,
    classify_utci,
    classify_wbgt,
    wbgt_color,
    calculate_nbs_coverage,
    get_latest_meteorology,
)
from .calculations.chain import WEATHER_LIMITS, clamp_weather, weather_heat_stress
from weather.calculations import climate


# ── constants ─────────────────────────────────────────────────────────
MAX_UTCI = 46       # extreme heat stress threshold
MAX_PET  = 41       # extreme heat stress threshold
MAX_WBGT = 35       # upper display bound for the WBGT gauge (above the 33 °C extreme band)
MAX_LST  = 50       # upper display bound for LST gauge

# ── shared helper ─────────────────────────────────────────────────────
def _get_adminUnit_data(level, location):
    """Fetch all urban-heat-related data for an administrative unit. Returns a dict."""
    adminUnit = resolve_admin_unit(level, location)
    if adminUnit is None:
        return None

    vegetation = calculate_vegetation_coverage(adminUnit)
    morphology = calculate_urban_morphology(adminUnit)
    thermal = get_thermal_indices(adminUnit)
    nbs = calculate_nbs_coverage(adminUnit)
    meteo = get_latest_meteorology(adminUnit)
    point = _unit_point(adminUnit)

    return {
        'adminUnit': adminUnit,
        'vegetation': vegetation,
        'morphology': morphology,
        'thermal': thermal,
        'nbs': nbs,
        'meteorology': meteo,
        'weather': _baseline_weather(point, meteo),
        'point': point,
    }


def _unit_point(adminUnit):
    """(lat, lng) of a point on the unit's surface in WGS84, None without a geometry."""
    geom = getattr(adminUnit, 'geom', None)
    if geom is None:
        return None
    point = geom.point_on_surface.transform(4326, clone=True)
    return (point.y, point.x)


def _baseline_weather(point, meteo):
    """
    The weather the what-if starts from: live Open-Meteo values at `point`
    ((lat, lng) on the unit, _unit_point; weather/live.py), else the latest
    stored station reading, else None. Keys: ta_c, rh_pct, wind_ms,
    kdown_wm2, source, time, description, icon.
    """
    from weather.live import current_weather_or_none

    if point is not None:
        live = current_weather_or_none(*point)
        if live is not None:
            return live
    return _station_weather(meteo)


def _station_weather(meteo):
    """A get_latest_meteorology() record in the what-if's keys (None without one)."""
    if not meteo or meteo.get('temperature_C') is None:
        return None
    when = meteo.get('datetime')
    return {
        'ta_c': meteo.get('temperature_C'),
        'rh_pct': meteo.get('humidity_pct'),
        'wind_ms': meteo.get('wind_speed_m_s'),
        'kdown_wm2': meteo.get('solar_radiation_W_m2'),
        'source': 'Weather station',
        'time': when.isoformat() if when else None,
        'description': None,
        'icon': '🌡️',
    }


def climate_param(params):
    """KNMI'23 scenario of the Scenarios panel (`?climate=2050_Hd`); the current climate when absent or invalid."""
    return climate.normalize(params.get('climate'))


def climate_heat_param(params):
    """Heat mode of the Scenarios panel (`?climate_heat=warmest` = heat-wave day); 'average' otherwise."""
    return climate.normalize_heat(params.get('climate_heat'))


def _month(when):
    """Month (1-12) of an ISO date/time string, None when it has none."""
    try:
        return int(str(when)[5:7])
    except (TypeError, ValueError):
        return None


def _year(when):
    """Year of an ISO date/time string, None when it has none (the scenario change is then not reduced)."""
    try:
        return int(str(when)[:4])
    except (TypeError, ValueError):
        return None


def _climate_weather(baseline, climate_key, heat=climate.HEAT_AVERAGE, point=None):
    """
    The observed baseline weather moved into a KNMI'23 scenario (delta-change
    of the observation's season, or of the season chosen as heat mode;
    weather/calculations/climate.py::season_for) and the
    display data of the scenario. heat='warmest' (heat-wave day) uses the
    warmest-day change of the key-figure station nearest to `point`
    ((lat, lng); De Bilt without one). Pure; the current climate returns the
    baseline unchanged.

    DAG edge: Climate_Change -> Meteorology (what-if only, never stored)
    """
    scenario = climate.describe(climate_key)
    heat = climate.normalize_heat(heat)
    station = climate.nearest_station(*(point or (None, None)))
    info = {
        'climate': scenario,
        'climate_heat': heat,
        'climate_heat_label': climate.HEAT_MODES[heat],
        'climate_station': station,
    }
    if not scenario['active'] or not baseline:
        return baseline, info
    month = _month(baseline.get('time'))
    observed_year = _year(baseline.get('time'))
    shifted = climate.apply_to_weather(baseline, climate_key, month, heat, station, observed_year)
    season = climate.season_for(heat, month)
    return shifted, {
        **info,
        'climate_season': season,
        'climate_observed_year': observed_year,
        'climate_observed': {name: baseline.get(name) for name in WEATHER_LIMITS},
        'climate_delta': {
            name: (round(shifted[name] - baseline[name], 1)
                   if shifted.get(name) is not None and baseline.get(name) is not None else None)
            for name in WEATHER_LIMITS
        },
    }


def weather_overrides(params):
    """The panel's weather what-if values from request params, clamped (bad values ignored)."""
    overrides = {}
    for name in WEATHER_LIMITS:
        raw = params.get(name)
        if raw in (None, ''):
            continue
        try:
            overrides[name] = clamp_weather(name, raw)
        except (TypeError, ValueError):
            continue
    return overrides


MOCK_DATA = {
    'adminUnit': type('adminUnit', (), {
        'adminUnitName': 'Demo', 'area_km2': 150,
        'currentPopulation': 500_000,
    })(),
    'vegetation': {
        'park_area_km2': 8.5,
        'green_lc_km2': 22.3,
        'total_green_km2': 30.8,
        'vegetation_coverage_pct': 20.5,
    },
    'morphology': {
        'building_count': 12_400,
        'avg_building_height_m': 9.2,
        'max_building_height_m': 42.0,
        'total_footprint_km2': 4.8,
        'street_count': 3_200,
        'avg_street_width_m': 8.5,
        'aspect_ratio': 1.08,
        'aspect_ratio_source': 'proxy',
    },
    'thermal': {
        'lst':   {'min': 22.1, 'max': 38.5, 'mean': 30.2, 'stddev': 3.1, 'count': 48000},
        'tmrt':  {'min': 18.5, 'max': 55.2, 'mean': 38.7, 'stddev': 8.2, 'count': 48000},
        'pet':   {'min': 14.0, 'max': 42.3, 'mean': 28.6, 'stddev': 5.4, 'count': 48000},
        'utci':  {'min': 12.5, 'max': 39.8, 'mean': 26.4, 'stddev': 4.8, 'count': 48000},
        'wbgt':  {'min': 19.0, 'max': 27.5, 'mean': 23.4, 'stddev': 2.1, 'count': 48000},
        'svf':  {'min': 0.12, 'max': 0.98, 'mean': 0.62, 'stddev': 0.18, 'count': 48000},
        'suhii': {'min': 0.5, 'max': 5.2, 'mean': 2.8, 'stddev': 1.1, 'count': 48000},
        'run': None,
    },
    'nbs': {
        'polygon_count': 45,
        'point_count': 120,
        'total_count': 165,
        'total_area_km2': 1.25,
        'total_area_m2': 1_250_000,
    },
    'meteorology': {
        'temperature_C': 22.5,
        'humidity_pct': 65.0,
        'wind_speed_m_s': 3.2,
        'precipitation_mm': 0.0,
        'solar_radiation_W_m2': 580.0,
        'datetime': None,
    },
}


def _weather_indicators(baseline, overrides):
    """
    Weather card + what-if: the values in use (baseline with any override),
    the baseline itself for the panel's reset, and the weather-only heat
    stress (urban_heat/calculations/chain.py). Pure.
    """
    baseline = baseline or {}
    overrides = overrides or {}
    current = {name: overrides.get(name, baseline.get(name)) for name in WEATHER_LIMITS}
    whatif = any(
        name in overrides and overrides[name] != baseline.get(name) for name in WEATHER_LIMITS
    )
    stress = weather_heat_stress(current['ta_c'], current['rh_pct'], current['wind_ms'], current['kdown_wm2'])
    wbgt = stress['wbgt_estimate_c'] if stress else None
    return {
        'weather': current,
        'weather_baseline': {name: baseline.get(name) for name in WEATHER_LIMITS},
        'weather_whatif': whatif,
        'weather_source': baseline.get('source'),
        'weather_time': baseline.get('time'),
        'weather_description': baseline.get('description'),
        'weather_icon': baseline.get('icon') or '🌡️',
        'weather_stress': stress,
        'weather_wbgt_category': classify_wbgt(wbgt),
        'weather_wbgt_color': wbgt_color(wbgt),
    }


def _pet_person(run):
    """Display values of the person behind a run's PET (urban_heat/calculations/person.py::describe)."""
    from urban_heat.calculations.person import describe

    return describe(run.get('person')) if run else None


def _build_indicators(data, weather_override=None, climate_key=climate.CURRENT,
                      climate_heat=climate.HEAT_AVERAGE):
    """
    Pure function: takes raw data dict, returns display-ready indicators.
    weather_override: the heat panel's weather what-if (weather_overrides()),
    applied on top of data['weather']; never stored.
    climate_key: a KNMI'23 scenario of the Scenarios panel; the sliders then
    start at the observed weather plus the scenario's change (_climate_weather).
    climate_heat: 'average' (Table 1 daily max/min) or 'warmest' (heat-wave day).
    """
    thermal = data.get('thermal', {})
    vegetation = data.get('vegetation', {})
    morphology = data.get('morphology', {})
    nbs = data.get('nbs', {})
    meteo = data.get('meteorology') or {}
    baseline, climate_info = _climate_weather(
        data.get('weather') or _station_weather(data.get('meteorology')), climate_key,
        climate_heat, data.get('point'))
    weather = _weather_indicators(baseline, weather_override)
    current = weather['weather']

    # Extract mean values from thermal indices (or None)
    lst_stats  = thermal.get('lst')
    tmrt_stats = thermal.get('tmrt')
    pet_stats  = thermal.get('pet')
    utci_stats = thermal.get('utci')
    wbgt_stats = thermal.get('wbgt')
    svf_stats  = thermal.get('svf')
    suhii_stats = thermal.get('suhii')

    lst_mean  = lst_stats['mean']  if lst_stats  else None
    tmrt_mean = tmrt_stats['mean'] if tmrt_stats else None
    pet_mean  = pet_stats['mean']  if pet_stats  else None
    utci_mean = utci_stats['mean'] if utci_stats else None
    wbgt_mean = wbgt_stats['mean'] if wbgt_stats else None
    svf_mean = svf_stats['mean']  if svf_stats  else None
    suhii_mean = suhii_stats['mean'] if suhii_stats else None

    return {
        # ── Thermal indices ──
        'lst_mean':   lst_mean,
        'lst_min':    lst_stats['min']  if lst_stats  else None,
        'lst_max':    lst_stats['max']  if lst_stats  else None,
        'lst_pct':    round(min(lst_mean / MAX_LST * 100, 100), 1) if lst_mean else 0,

        'tmrt_mean':  tmrt_mean,
        'tmrt_min':   tmrt_stats['min'] if tmrt_stats else None,
        'tmrt_max':   tmrt_stats['max'] if tmrt_stats else None,

        'pet_mean':   pet_mean,
        'pet_min':    pet_stats['min']  if pet_stats  else None,
        'pet_max':    pet_stats['max']  if pet_stats  else None,
        'pet_pct':    round(min(pet_mean / MAX_PET * 100, 100), 1) if pet_mean else 0,
        'pet_category': classify_pet(pet_mean),
        # The person the PET is felt by (the run's person pill; reference person by default)
        'pet_person': _pet_person(thermal.get('run')) if pet_stats else None,

        'utci_mean':  utci_mean,
        'utci_min':   utci_stats['min'] if utci_stats else None,
        'utci_max':   utci_stats['max'] if utci_stats else None,
        'utci_pct':   round(min(utci_mean / MAX_UTCI * 100, 100), 1) if utci_mean else 0,
        'utci_category': classify_utci(utci_mean),

        'wbgt_mean':  wbgt_mean,
        'wbgt_min':   wbgt_stats['min'] if wbgt_stats else None,
        'wbgt_max':   wbgt_stats['max'] if wbgt_stats else None,
        'wbgt_pct':   round(min(wbgt_mean / MAX_WBGT * 100, 100), 1) if wbgt_mean else 0,
        'wbgt_category': classify_wbgt(wbgt_mean),
        'wbgt_color': wbgt_color(wbgt_mean),

        'svf_mean':   svf_mean,
        'svf_min':    svf_stats['min']  if svf_stats  else None,
        'svf_max':    svf_stats['max']  if svf_stats  else None,
        'svf_pct':    round(svf_mean * 100, 1) if svf_mean else 0,

        'suhii_mean': suhii_mean,
        'suhii_min':  suhii_stats['min'] if suhii_stats else None,
        'suhii_max':  suhii_stats['max'] if suhii_stats else None,

        # The raster row behind each number, for the card's "Show on map"
        # (None without a raster, e.g. MOCK_DATA: the button is then left out)
        'map_raster': {
            name: (s or {}).get('id')
            for name, s in (('lst', lst_stats), ('pet', pet_stats), ('utci', utci_stats),
                            ('wbgt', wbgt_stats), ('svf', svf_stats), ('suhii', suhii_stats))
        },

        # The SOLWEIG run behind Tmrt/PET/UTCI (one run, same hour and extent)
        'thermal_run':          thermal.get('run'),
        'tmrt_coverage_pct':    tmrt_stats.get('coverage_pct') if tmrt_stats else None,
        'pet_coverage_pct':     pet_stats.get('coverage_pct') if pet_stats else None,
        'utci_coverage_pct':    utci_stats.get('coverage_pct') if utci_stats else None,

        # ── Vegetation ──
        'vegetation_pct':     vegetation.get('vegetation_coverage_pct', 0),
        'park_area_km2':      vegetation.get('park_area_km2', 0),
        'green_lc_km2':       vegetation.get('green_lc_km2', 0),
        'total_green_km2':    vegetation.get('total_green_km2', 0),

        # ── Urban morphology ──
        'building_count':     morphology.get('building_count', 0),
        'avg_height_m':       morphology.get('avg_building_height_m', 0),
        'max_height_m':       morphology.get('max_building_height_m', 0),
        'footprint_km2':      morphology.get('total_footprint_km2', 0),
        'avg_street_width_m': morphology.get('avg_street_width_m', 0),
        'aspect_ratio':       morphology.get('aspect_ratio', 0),
        'aspect_ratio_source': morphology.get('aspect_ratio_source', 'proxy'),
        'canyon_streets':     morphology.get('canyon_streets', 0),
        'canyon_open_pct':    morphology.get('canyon_open_pct', 0),
        'canyon_deep_pct':    morphology.get('canyon_deep_pct', 0),

        # ── NBS (response) ──
        'nbs_count':          nbs.get('total_count', 0),
        'nbs_area_km2':       nbs.get('total_area_km2', 0),
        'nbs_area_m2':        nbs.get('total_area_m2', 0),

        # ── Meteorology (live or station baseline, with the what-if applied) ──
        'air_temp_C':         current['ta_c'],
        'humidity_pct':       current['rh_pct'],
        'wind_speed_m_s':     current['wind_ms'],
        'solar_radiation':    current['kdown_wm2'],
        'station_air_temp_C': meteo.get('temperature_C'),
        **weather,
        **climate_info,
    }


# ── views ─────────────────────────────────────────────────────────────
def compute_indicators(level, location, params):
    """
    (data, indicators) of one unit for the query `params` (weather what-if `ta_c`, `rh_pct`,
    `wind_ms`, `kdown_wm2`; `climate`, `heat`; `vegetation_pct`; any mapping with .get). The
    one entry point of the panel views and the OGC process (ogcapi/processes/indicators.py).
    Writes nothing.
    """
    data = _get_adminUnit_data(level, location)
    if data is None:
        data = MOCK_DATA
    indicators = _build_indicators(data, weather_overrides(params), climate_param(params),
                                   climate_heat_param(params))
    try:
        veg = float(params['vegetation_pct'])
        if veg == veg and abs(veg) != float('inf'):   # finite only: NaN/inf are not valid JSON
            indicators['vegetation_pct'] = min(max(veg, 0.0), 100.0)   # display only: the slider value
    except (KeyError, TypeError, ValueError):
        pass
    return data, indicators


def heat_indicators(request, level, location):
    """Main urban heat dashboard view.

    Serves the full page on normal requests, or just the panel
    partial on HTMX requests (for embedding in the main map sidebar).
    """
    from core import whatif_state

    params = whatif_state.params(request)
    climate_key = climate_param(params)
    climate_heat = climate_heat_param(params)
    data, indicators = compute_indicators(level, location, params)
    context = {
        'adminUnit': data['adminUnit'],
        'level': level,
        'location': location,
        'climate_key': climate_key,
        'climate_heat': climate_heat,
        'indicators': indicators,
    }

    if request.headers.get('HX-Request'):
        return render(request, 'urban_heat/partials/indicators_panel.html', context)
    return render(request, 'urban_heat/heat_indicators.html', context)


def recalculate_indicators(request, level, location):
    """HTMX endpoint: recalculate with optional vegetation and weather overrides.

    What-ifs: "what if vegetation coverage were X%?" and "what if the air
    temperature / humidity / wind / radiation were ...?" (ta_c, rh_pct,
    wind_ms, kdown_wm2). Nothing is written.
    """
    from core import whatif_state

    _, indicators = compute_indicators(level, location, whatif_state.params(request))
    return render(request, 'urban_heat/partials/indicators_grid.html', {'indicators': indicators})
