from django.shortcuts import render, redirect

import re
import json
from django.http import HttpResponse, JsonResponse, Http404
from django.core.serializers import serialize
from django.contrib.gis.db import models as gis_models
from django.db import connection, transaction
from django.apps import apps

from django.conf import settings
from django.urls import reverse

from core.utils import VECTOR_REGISTRY, WMS_REGISTRY, RASTER_REGISTRY, MODEL_REGISTRY, without_raster_data
from .styles.rasterStyles import raster_display_name
from core.editing import editable_keys, is_editable
from .styles.layerStyles import FALLBACK_COLORS
from .styles.overrides import vector_overrides, vector_style
from core.http import problem


# Ordered from most specific to least — first match wins
_UNIT_PATTERNS = [
    (r'\bppl/km[²2]\b|people per square kilo',      'ppl/km²'),
    (r'\bMm[³3]/(?:day|d)\b|Million cubic meters? per day',  'Mm³/day'),
    (r'\bMm[³3]/(?:yr|year)\b|Million cubic meters? per year', 'Mm³/yr'),
    (r'\bm[³3]/(?:yr|year)\b|cubic meters? per year',          'm³/yr'),
    (r'\bm[³3]/(?:day|d)\b|cubic meters? per day',             'm³/day'),
    (r'\bL/person/day\b|liters? per person per day',            'L/person/day'),
    (r'\bEUR/m[³3]\b|EUR per cubic met',             '€/m³'),
    (r'\bcm/h\b|centimeters? per hour',              'cm/h'),
    (r'\bmm/h\b|millimet(?:er|re)s? per hour',       'mm/h'),
    (r'\bkg[_ ]CO2/h\b|kg CO2 per hour',             'kg CO₂/h'),
    (r'\bkm[²2]\b|square kilo',                      'km²'),
    (r'\bm[²2]\b|square met',                        'm²'),
    (r'\bkm\b|kilometer',                            'km'),
    (r'\b(?:EUR|euro)\b',                            '€'),
    (r'\bh(?:ours?)? per day\b',                     'h/day'),
    (r'\bhours?\b',                                  'h'),
    (r'%\s*per\s*year|percent.*per\s*year',          '%/yr'),
    (r'\bin\s*%\b|percent(?:age)?',                  '%'),
]


def _extract_unit(help_text: str) -> str | None:
    if not help_text:
        return None
    for pattern, unit in _UNIT_PATTERNS:
        if re.search(pattern, help_text, re.IGNORECASE):
            return unit
    return None


def _humanize_field_name(name: str) -> str:
    """'usageFunction' -> 'Usage function', 'height_m' -> 'Height m',
    'totalOPEX_EUR' -> 'Total OPEX EUR': camelCase and snake_case split into
    sentence-case words, all-caps acronyms kept."""
    words = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name).replace('_', ' ').split()
    words = [w if len(w) > 1 and w.isupper() else w.lower() for w in words]
    text = ' '.join(words)
    return text[:1].upper() + text[1:]


def _field_label(field) -> str:
    """The field's explicit verbose_name, else a readable version of its name.
    Django's automatic verbose_name only swaps '_' for ' ', which turns
    camelCase fields into 'usageFunction' (and .title() into 'Usagefunction')."""
    if getattr(field, '_verbose_name', None):
        return str(field.verbose_name)[:1].upper() + str(field.verbose_name)[1:]
    return _humanize_field_name(field.name)


# Columns of an FK's target shown in a layer's popup besides the FK's display
# field: {model label: {fk name: [(related field, popup label or None)]}}.
# They reach the GeoJSON as "<fk>__<field>" (one more column on the existing
# JOIN), and _field_metadata labels them. A "…__name" property becomes the
# popup title (Layers.js::_featureTitleKey). Styles can match on them too
# (soil_type__unitCode, mainMap/styles/soilStyles.py).
POPUP_RELATED_FIELDS = {
    'physicalEnv.SoilArea': {
        'soil_type': [
            ('name', None),
            ('unitCode', 'Soil unit'),
            ('unitName', 'Soil unit name'),
            ('soilGroup', None),
            ('infiltrationMin_mm_h', 'Infiltration rate min'),
            ('infiltrationMax_mm_h', 'Infiltration rate max'),
        ],
    },
}


# Columns kept in a layer's GeoJSON (styles and tools can read them) but left
# out of its click popup, which shows a short summary: {model label: {field}}.
# The neighborhood's CBS profile is shown in the Population panel instead
# (mainMap/views_population.py).
POPUP_HIDDEN_FIELDS = {
    'administrative.Neighborhood': {
        'populationDate', 'onePersonHouseholds_pct', 'men', 'women',
        'age0_15_pct', 'age15_25_pct', 'age25_45_pct', 'age45_65_pct', 'age65plus_pct',
        'householdsWithChildren_pct', 'avgHouseholdSize',
        'gasUse_m3', 'electricityUse_kWh', 'gasFreeDwellings_pct',
        'socialAssistance', 'aowRecipients', 'carsPerHousehold', 'energyDataSource',
        'last_updated',
    },
}


def _popup_related_fields(model):
    """[(fk field, related field, property key, label)] configured for `model`."""
    out = []
    for fk_name, extras in POPUP_RELATED_FIELDS.get(model._meta.label, {}).items():
        fk = model._meta.get_field(fk_name)
        for field_name, label in extras:
            rel = fk.related_model._meta.get_field(field_name)
            out.append((fk, rel, f'{fk_name}__{field_name}', label))
    return out


def _field_meta_entry(field, label=None) -> dict:
    help_text = str(getattr(field, 'help_text', '') or '')
    field_class = type(field).__name__
    if 'DateTime' in field_class:
        field_type = 'datetime'
    elif 'Date' in field_class:
        field_type = 'date'
    else:
        field_type = 'other'
    return {
        'label': label or _field_label(field),
        'help_text': help_text,
        'unit': _extract_unit(help_text),
        'type': field_type,
    }


def _field_metadata(model) -> dict:
    """Return {field_name: {label, help_text, unit}} for simple (non-geometry)
    fields, plus the related columns of POPUP_RELATED_FIELDS. Fields in
    POPUP_HIDDEN_FIELDS get popup=False (Layers.js::_popupTable skips them)."""
    meta = {}
    hidden = POPUP_HIDDEN_FIELDS.get(model._meta.label, set())
    for f in model._meta.get_fields():
        if f.many_to_many or f.one_to_many:
            continue
        if isinstance(f, gis_models.GeometryField):
            continue
        if not hasattr(f, 'column'):
            continue
        meta[f.name] = _field_meta_entry(f)
        if f.name in hidden:
            meta[f.name]['popup'] = False
    for _fk, rel, key, label in _popup_related_fields(model):
        meta[key] = _field_meta_entry(rel, label)
    return meta



def _display_field(related_model):
    """Pick the field on a related model that best represents it in a popup:
    the first plain CharField (e.g. cityName, districtName), falling back to the PK."""
    for mf in related_model._meta.get_fields():
        if not hasattr(mf, 'column') or mf.is_relation or mf.primary_key:
            continue
        if mf.get_internal_type() == 'CharField':
            return mf
    return related_model._meta.pk


def map_view(request):
    """Display the map page."""
    from weather.calculations import climate

    context = {
        'mapbox_access_token': settings.MAPBOX_ACCESS_TOKEN,
        # The time menu's choices (Map simplification step 3), from the
        # same tables the Scenarios panel uses
        'climate_pathways': climate.PATHWAYS,
        'climate_heat_modes': climate.HEAT_MODES,
    }
    return render(request, 'mainMap.html', context)


def landing_view(request):
    """Display the landing page. Static content: no database queries."""
    return render(request, 'mainMap/landing.html')

def admin_unit_at_point(request):
    """
    Point-in-polygon lookup for the map center: resolve the smallest
    administrative unit (Neighborhood > District > City > Province)
    containing the given WGS84 point and return its level, name, and
    population.
    URL: /map/admin-unit/?lng=<lng>&lat=<lat>
    """
    from administrative.admin_units import ADMIN_LEVELS, resolve_admin_unit_at_point

    try:
        lng = float(request.GET.get('lng'))
        lat = float(request.GET.get('lat'))
    except (TypeError, ValueError):
        return problem(400, 'lng and lat query params are required')

    level, unit = resolve_admin_unit_at_point(lng, lat)
    if unit is None:
        return JsonResponse({'level': None, 'location': None, 'population': None})

    name_field = ADMIN_LEVELS[level][1]
    return JsonResponse({
        'level': level,
        'location': getattr(unit, name_field),
        'population': unit.currentPopulation,
    })

def _resolve_summary_unit(request):
    """
    The administrative unit the population views talk about, as
    (level, unit, is_selection).

    `level`/`location` are the unit the user explicitly picked. Without them (or
    if they match no record) the WGS84 `lng`/`lat` of the map center is resolved
    to its smallest unit and then to that unit's City (a Province has none, so a
    point that only falls inside a province reports the province).
    """
    from administrative.admin_units import city_of, resolve_admin_unit, resolve_admin_unit_at_point

    level = request.GET.get('level')
    if level and request.GET.get('location'):
        try:
            unit = resolve_admin_unit(level, request.GET['location'])
        except Exception:  # e.g. duplicate names: treat as "nothing selected"
            unit = None
        if unit is not None:
            return level, unit, True

    try:
        lng = float(request.GET.get('lng'))
        lat = float(request.GET.get('lat'))
    except (TypeError, ValueError):
        return None, None, False

    level, unit = resolve_admin_unit_at_point(lng, lat)
    city = city_of(unit) if unit is not None else None
    if city is not None:
        return 'city', city, False
    return level, unit, False


def _unit_context(level, unit, is_selection):
    from administrative.admin_units import ADMIN_LEVELS

    if unit is None:
        return {'unit': None, 'is_selection': is_selection}
    model, name_field = ADMIN_LEVELS[level]
    return {
        'unit': unit,
        'is_selection': is_selection,
        'level_label': model._meta.verbose_name.title(),
        'name': getattr(unit, name_field),
    }


def dashboard_summary(request):
    """
    HTMX partial for the Dashboard panel: total population of the selected
    administrative unit, or of the city around the map center when nothing is
    selected. (The forecast graph and what-if controls live in the bottom dock,
    see population_panel.)
    URL: /map/dashboard/summary/?level=<level>&location=<name>[&lng=<lng>&lat=<lat>]
    """
    level, unit, is_selection = _resolve_summary_unit(request)
    return render(request, 'mainMap/partials/dashboard_summary.html',
                  _unit_context(level, unit, is_selection))


def population_panel(request):
    """
    HTML for the bottom dock opened from the Population pill: today's population,
    the projection for the selected year, the forecast graph and the what-if
    controls. It is separate from the side panel so an indicator panel can stay
    open next to it.
    URL: /map/population/panel/?level=&location=&lng=&lat=&year=&pop_scenario=&pop_growth=
    """
    from administrative.calculations.population import population_params
    from .charts import build_population_chart, build_population_stats

    level, unit, is_selection = _resolve_summary_unit(request)
    pop_scenario, pop_growth = population_params(request.GET)
    try:
        year = int(request.GET.get('year'))
    except (TypeError, ValueError):
        year = None

    context = _unit_context(level, unit, is_selection)
    context.update({'pop_scenario': pop_scenario, 'pop_growth': pop_growth, 'year': year})
    if unit is not None:
        current = unit.currentPopulation or 0
        context['chart'] = build_population_chart(unit, pop_scenario, pop_growth, year, current)
        context['stats'] = build_population_stats(unit, pop_scenario, pop_growth, year, current)
    return render(request, 'mainMap/partials/population_panel.html', context)


# Rows of the Scenarios panel's effects table: (section, indicator key, label,
# unit, decimals). Keys index the dicts built by `_heat_effects` /
# `_water_effects`; a row is left out when both sides are None.
CLIMATE_EFFECT_ROWS = (
    ("Urban heat", "ta_c", "Air temperature", "°C", 1),
    ("Urban heat", "rh_pct", "Relative humidity", "%", 0),
    ("Urban heat", "wind_ms", "Wind speed", "m/s", 1),
    ("Urban heat", "kdown_wm2", "Solar radiation", "W/m²", 0),
    ("Urban heat", "apparent_shade_c", "Feels like, shade", "°C", 1),
    ("Urban heat", "apparent_sun_c", "Feels like, sun", "°C", 1),
    ("Urban heat", "wbgt_estimate_c", "WBGT (estimate)", "°C", 1),
    ("Water supply", "population", "Population", "", 0),
    ("Water supply", "total_demand_Mm3", "Water demand", "Mm³/yr", 2),
    ("Water supply", "balance_Mm3", "Supply − demand", "Mm³/yr", 2),
    ("Water supply", "supply_security", "Supply security", "%", 1),
    ("Water supply", "rain_mm", "Design rain event", "mm", 1),
    ("Water supply", "event_runoff_mm", "Event runoff", "mm", 1),
    ("Water supply", "infiltration_pct", "Event infiltration", "%", 1),
    ("Water supply", "recharge_rain_mm_yr", "Yearly rain", "mm/yr", 0),
    ("Water supply", "recharge_et_mm_yr", "Evapotranspiration", "mm/yr", 0),
    ("Water supply", "recharge_mm_yr", "Groundwater recharge", "mm/yr", 0),
    ("Water supply", "recharge_Mm3_yr", "Groundwater recharge", "Mm³/yr", 2),
)


# Which way is worse, per effects-table label (what-if and stored runs): the
# Change column is coloured red when the change makes things worse, teal when
# better, uncoloured when the label is not listed (no judgement, e.g.
# population, humidity, wind). Display only.
CHANGE_WORSE_WHEN_UP = frozenset({
    "Air temperature", "Solar radiation", "Feels like, shade", "Feels like, sun",
    "WBGT (estimate)", "WBGT", "Mean radiant temperature", "UTCI", "PET",
    "Water demand", "Design rain event", "Event runoff", "Homes to build",
})
CHANGE_BETTER_WHEN_UP = frozenset({
    "Supply − demand", "Supply security", "Event infiltration", "Groundwater recharge",
})
# A change of at least this share of the current value gets the strong colour.
CHANGE_STRONG_SHARE = 0.10


def change_tone(label, now, change):
    """
    Pure: CSS tone of an effects-table change, 'worse' / 'better' plus
    ' strong' for a change of ≥ CHANGE_STRONG_SHARE of the current value;
    '' for no change, an unknown change or a label without a direction.
    """
    if not change:
        return ""
    if label in CHANGE_WORSE_WHEN_UP:
        tone = "worse" if change > 0 else "better"
    elif label in CHANGE_BETTER_WHEN_UP:
        tone = "better" if change > 0 else "worse"
    else:
        return ""
    if not now or abs(change) >= CHANGE_STRONG_SHARE * abs(now):
        tone += " strong"
    return tone


def _heat_effects(indicators):
    """The weather (with the scenario's change) and its heat stress, from urban_heat's _build_indicators."""
    return {**(indicators.get('weather') or {}), **(indicators.get('weather_stress') or {})}


def climate_effect_rows(now, future):
    """
    Pure: the effects table of the Scenarios panel, one row per
    CLIMATE_EFFECT_ROWS entry with both values and the change (future - now).
    """
    rows = []
    for section, key, label, unit, decimals in CLIMATE_EFFECT_ROWS:
        a, b = now.get(key), future.get(key)
        if a is None and b is None:
            continue
        change = round(b - a, decimals) if a is not None and b is not None else None
        rows.append({
            'section': section, 'label': label, 'unit': unit, 'decimals': decimals,
            'now': None if a is None else round(a, decimals),
            'future': None if b is None else round(b, decimals),
            'change': change,
            'tone': change_tone(label, a, change),
        })
    return rows


def _resolve_unit(level, location):
    """The admin unit of a panel URL, or None (demo / unknown)."""
    from administrative.admin_units import resolve_admin_unit
    return resolve_admin_unit(level, location)


def compute_climate_effects(params):
    """
    The context of the Scenarios panel's effects table for the query `params` (`climate`,
    `heat`, `level`, `location`, `pop_scenario`, `pop_growth`; any mapping with .get).
    Shared by the view below and the OGC process (ogcapi/processes/climate.py). Writes nothing.
    See climate_effects for the equations and DAG edges.
    """
    from administrative.calculations.population import is_extrapolated, population_params
    from urban_heat import views as heat_views
    from watersupply import views as water_views
    from weather.calculations import climate

    key = climate.normalize(params.get('climate'))
    heat = climate.normalize_heat(params.get('heat'))
    level = params.get('level') or 'province'
    location = params.get('location') or 'Demo'
    pop_scenario, pop_growth = population_params(params)
    now_year, future_year = climate.CURRENT_POPULATION_YEAR, climate.population_year(key)

    heat_data = heat_views._get_adminUnit_data(level, location) or heat_views.MOCK_DATA
    heat_now = heat_views._build_indicators(heat_data, None, climate.CURRENT, heat)
    heat_future = heat_views._build_indicators(heat_data, None, key, heat)

    def water(year, climate_key):
        data = water_views._get_adminUnit_data(level, location, year, pop_scenario, pop_growth)
        return water_views._build_indicators(data or water_views.MOCK_DATA, climate_key=climate_key)

    water_now = water(now_year, climate.CURRENT)
    water_future = water_now if future_year == now_year and key == climate.CURRENT else water(future_year, key)

    rows = climate_effect_rows(
        {**_heat_effects(heat_now), **water_now},
        {**_heat_effects(heat_future), **water_future},
    )
    return {
        'scenario': climate.describe(key),
        'heat_label': climate.HEAT_MODES[heat],
        'now_year': now_year,
        'future_year': future_year,
        'unit_name': getattr(heat_data.get('adminUnit'), 'name', None) or location,
        'future_extrapolated': is_extrapolated(_resolve_unit(level, location), future_year),
        'weather_source': heat_now.get('weather_source'),
        'rows': rows,
        'using_mock': heat_data is heat_views.MOCK_DATA,   # unknown unit: the demo data answered
    }


def climate_effects(request):
    """
    Effects of a KNMI'23 scenario on the Water Supply and Urban Heat
    indicators of the selected unit: the current climate with the 2025
    population against the scenario with its horizon year's population
    (weather/calculations/climate.py::population_year). Both sides run the
    panels' own _build_indicators (urban_heat, watersupply) with the same
    population what-if (`pop_scenario`, `pop_growth`); nothing is written.
    URL: /map/climate/effects/?climate=&heat=&level=&location=&pop_scenario=&pop_growth=
    DAG edges: Climate_Change -> Meteorology (what-if),
               Population_Growth -> Total_Population -> Total_Water_Demand
    """
    return render(request, 'mainMap/partials/climate_effects.html', compute_climate_effects(request.GET))


# ── GeoJSON endpoint tuning (docs/PERFORMANCE.md §1) ─────────────────────────
# 5 decimal places of a degree is ~1.1 m (latitude; ~0.7 m east-west at 52 N): under
# 2 screen pixels up to zoom 18, so vertex snapping only shows when zoomed in further.
# PostGIS's default of 9 only makes the payload bigger. /ogc/v1 keeps 7 (ogcapi/provider.py).
GEOJSON_PRECISION = 5
# Below this zoom, lines and polygons are simplified to about one screen pixel.
GEOJSON_SIMPLIFY_BELOW_ZOOM = 14
# Metres per pixel at zoom 0 on the equator for Mapbox GL's 512 px tiles.
_MAPBOX_METRES_PER_PIXEL_Z0 = 78271.517
_METRES_PER_DEGREE = 111_320.0
GEOJSON_CACHE_ALIAS = 'geojson'
# Short on purpose: edits made outside Django (QGIS, psql, other people's
# scripts) don't invalidate the cache, so this bounds how stale the map can get.
GEOJSON_CACHE_TTL = 120
# Whole-table responses of large layers are not cached: a local-memory cache
# would hold every one of them per process. Those layers load by viewport.
GEOJSON_CACHE_MAX_BYTES = 8 * 1024 * 1024


def _parse_bbox(raw):
    """`minLng,minLat,maxLng,maxLat` (WGS84) -> tuple of floats; ValueError if malformed."""
    parts = [float(v) for v in raw.split(',')]
    if len(parts) != 4:
        raise ValueError("bbox needs 4 comma-separated numbers")
    min_lng, min_lat, max_lng, max_lat = parts
    if not (-180 <= min_lng < max_lng <= 180 and -90 <= min_lat < max_lat <= 90):
        raise ValueError("bbox must be minLng,minLat,maxLng,maxLat in WGS84")
    return min_lng, min_lat, max_lng, max_lat


def _simplify_tolerance(zoom, lat, geodetic):
    """About one screen pixel at `zoom`, in the storage CRS's units (metres, or degrees if geodetic)."""
    import math
    metres = _MAPBOX_METRES_PER_PIXEL_Z0 * math.cos(math.radians(lat)) / (2 ** zoom)
    return metres / _METRES_PER_DEGREE if geodetic else metres


def _manager_filter(model):
    """
    (sql, params) restricting `t` to the rows of the model's default manager,
    or None when the manager does not filter. Lets a proxy with a filtering
    manager (e.g. housing.ResidentialProperty) be a layer on its parent's table.
    """
    qs = model._default_manager.all()
    if not qs.query.where:
        return None
    sql, params = qs.values('pk').query.sql_with_params()
    return f't."{model._meta.pk.column}" IN ({sql})', list(params)


def _geojson_sql(model, geom_field, bbox=None, zoom=None):
    """
    (sql, params) returning the layer as one FeatureCollection JSON text.

    - FK columns come from LEFT JOINs on the related table (one hash join
      per FK) instead of a correlated sub-SELECT evaluated once per row.
    - `bbox` restricts the rows with `&&`, which uses the geometry's GiST index.
    - `zoom` below GEOJSON_SIMPLIFY_BELOW_ZOOM simplifies lines/polygons to
      about one pixel before reprojecting.
    """
    table = model._meta.db_table
    joins = []
    parts = []
    related_extras = {}
    for fk, rel, key, _label in _popup_related_fields(model):
        related_extras.setdefault(fk.name, []).append((rel, key))
    for f in model._meta.get_fields():
        if isinstance(f, gis_models.GeometryField):
            continue
        if f.many_to_many or f.one_to_many or not hasattr(f, 'column'):
            continue
        if f.is_relation and f.many_to_one:
            # FK fields: show the related object's name instead of its raw id
            related_model = f.related_model
            alias = f"j{len(joins)}"
            joins.append(
                f'LEFT JOIN "{related_model._meta.db_table}" {alias} '
                f'ON {alias}."{related_model._meta.pk.column}" = t."{f.column}"'
            )
            parts.append(f"'{f.name}', {alias}.\"{_display_field(related_model).column}\"")
            for rel, key in related_extras.get(f.name, []):
                parts.append(f"'{key}', {alias}.\"{rel.column}\"")
        else:
            parts.append(f"'{f.name}', t.\"{f.column}\"")
    props_expr = f"json_build_object({', '.join(parts)})" if parts else "'{}'::json"

    params = []
    geom_expr = f't."{geom_field.column}"'
    is_point = geom_field.geom_type in ('POINT', 'MULTIPOINT')
    if zoom is not None and zoom < GEOJSON_SIMPLIFY_BELOW_ZOOM and not is_point:
        lat = (bbox[1] + bbox[3]) / 2 if bbox else 52.0   # the Netherlands, when no viewport is given
        geom_expr = f"ST_SimplifyPreserveTopology({geom_expr}, %s)"
        params.append(_simplify_tolerance(zoom, lat, geom_field.geodetic(connection)))

    conditions = []
    if bbox:
        conditions.append(
            f't."{geom_field.column}" && '
            f'ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), {geom_field.srid})'
        )
        params.extend(bbox)
    manager_filter = _manager_filter(model)
    if manager_filter:
        conditions.append(manager_filter[0])
        params.extend(manager_filter[1])
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    sql = f"""
        SELECT json_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(json_agg(f.feature), '[]'::json)
        )::text
        FROM (
            SELECT json_build_object(
                'type', 'Feature',
                'geometry', ST_AsGeoJSON(ST_Transform({geom_expr}, 4326), {GEOJSON_PRECISION})::json,
                'properties', {props_expr}
            ) AS feature
            FROM "{table}" t
            {' '.join(joins)}
            {where}
        ) f
    """
    return sql, params


def model_geojson(request, app_label, model_name):
    """
    Generic GeoJSON endpoint for any registered vector model.
    URL: /map/layers/<app_label>/<model_name>/geojson/[?bbox=minLng,minLat,maxLng,maxLat][&zoom=z]

    Without `bbox` the whole layer is returned. The map requests large
    layers by viewport instead (Layers.js, VIEWPORT_LOAD_MIN_FEATURES).
    Responses are cached per (layer, bbox, whole zoom level) and invalidated
    whenever the layer's rows change (core/cache.py).
    """
    from core.cache import get_cache, layer_version

    key = f"{app_label}.{model_name}"
    if key not in VECTOR_REGISTRY:
        raise Http404(f"Model {key} not found in registry")
    model = VECTOR_REGISTRY[key]

    geom_field = next(
        (f for f in model._meta.get_fields() if isinstance(f, gis_models.GeometryField)), None
    )
    if geom_field is None:
        raise Http404(f"Model {key} has no geometry field")

    try:
        bbox = _parse_bbox(request.GET['bbox']) if request.GET.get('bbox') else None
        # Whole zoom levels only: the simplification tolerance and the cache
        # key then change once per level instead of on every wheel tick.
        zoom = int(float(request.GET['zoom'])) if request.GET.get('zoom') else None
    except ValueError as exc:
        return problem(400, str(exc))

    cache = get_cache(GEOJSON_CACHE_ALIAS)
    # 4 decimals, as the map sends them (Config.js COORD_DECIMALS)
    bbox_key = ','.join(f'{v:.4f}' for v in bbox) if bbox else 'all'
    zoom_key = zoom if zoom is not None and zoom < GEOJSON_SIMPLIFY_BELOW_ZOOM else 'full'
    cache_key = f"geojson:{key}:{layer_version(model)}:{bbox_key}:{zoom_key}"

    body = cache.get(cache_key)
    cache_status = 'HIT'
    if body is None:
        cache_status = 'MISS'
        sql, params = _geojson_sql(model, geom_field, bbox, zoom)
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            body = cursor.fetchone()[0]
        if len(body) <= GEOJSON_CACHE_MAX_BYTES:
            cache.set(cache_key, body, GEOJSON_CACHE_TTL)

    # PostgreSQL already produced the JSON text; parsing it into Python and
    # re-serialising it (JsonResponse) would only cost time and memory.
    response = HttpResponse(body, content_type='application/json')
    response['X-Cache'] = cache_status
    return response


# Above this many rows (planner estimate, pg_class.reltuples) the catalog shows
# the estimate instead of an exact count(*): the map only uses the count to pick
# viewport loading (Config.js VIEWPORT_LOAD_MIN_FEATURES, 5 000), and an exact
# count scans the whole table (~0.1-0.5 s each for land cover, buildings).
ESTIMATED_COUNT_MIN_ROWS = 50_000


def _row_estimates(models):
    """{db_table: reltuples} for the given models, in one query (-1 = never analysed)."""
    tables = sorted({m._meta.db_table for m in models})
    if not tables:
        return {}
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT t, c.reltuples FROM unnest(%s::text[]) AS t "
            "JOIN pg_class c ON c.oid = to_regclass(quote_ident(t))",
            [tables],
        )
        return dict(cursor.fetchall())


def _layer_count(model, estimates):
    """
    (count, estimated). The planner's estimate for big tables of plain models;
    an exact count for small tables, proxies and models whose default manager
    filters (e.g. UrbanisationCellLocal), since the estimate covers the whole table.
    """
    estimate = estimates.get(model._meta.db_table, -1)
    if (estimate >= ESTIMATED_COUNT_MIN_ROWS and not model._meta.proxy
            and not model._default_manager.get_queryset().query.where):
        return int(estimate), True
    try:
        return model.objects.count(), False
    except Exception:
        return 0, False


# Registered models (importer, API) that are data inputs, not map layers: the PC4/PC6 postcode areas
# feed the housing price model, the accessibility points/network are results read through the
# dashboard, and StreetCanyon copies the Street lines (its H/W is read from the street's canyon).
NOT_ON_MAP = frozenset({
    'administrative.Postcode4', 'administrative.Postcode6',
    'builtup.AccessibilityWalk', 'builtup.AccessibilityBike', 'builtup.NetworkEdge',
    'builtup.StreetCanyon',
})


def available_layers(request):
    """
    Returns a list of all available layers (models with geometry fields).
    URL: /map/layers/
    Optional ?app_labels=common,builtup restricts the response to those
    apps. Every entry costs at least one model.objects.count() (WMS/raster
    entries cost a full .objects.all() query too), so computing the whole
    registry on every call is the main reason map init used to be slow —
    the frontend now asks for just 'common' first and fetches the rest of
    the catalog in the background (see Layers.js:fetchAvailableLayers).
    """
    layers = []

    color_index = 0
    # One query each for the whole catalog, not one per layer
    style_overrides = vector_overrides()
    editable = editable_keys() if request.user.is_staff else set()

    app_labels_param = request.GET.get('app_labels')
    allowed_app_labels = set(app_labels_param.split(',')) if app_labels_param else None

    vector_models = {
        key: model for key, model in VECTOR_REGISTRY.items()
        if key not in NOT_ON_MAP
        and (allowed_app_labels is None or key.split('.')[0] in allowed_app_labels)
    }
    estimates = _row_estimates(vector_models.values())

    for key, model in vector_models.items():

        # Find geometry field
        geom_field = None
        geom_type = None

        for field in model._meta.get_fields():
            if isinstance(field, gis_models.GeometryField):
                geom_field = field.name
                # Determine geometry type
                field_type = type(field).__name__
                if 'Point' in field_type:
                    geom_type = 'point'
                elif 'Line' in field_type:
                    geom_type = 'line'
                else:
                    geom_type = 'polygon'
                break
        
        if geom_field:
            app_label, model_name = key.split('.')

            count, count_estimated = _layer_count(model, estimates)

            # Default style + the staff's override (mainMap/styles/overrides.py)
            color, style_layers, legend = vector_style(
                key, FALLBACK_COLORS[color_index % len(FALLBACK_COLORS)], style_overrides)

            layer_entry = {
                'key': key,
                'app_label': app_label,
                'model_name': model_name,
                'display_name': model._meta.verbose_name_plural.title(),
                'url': f'/map/layers/{app_label}/{model_name}/geojson/',
                'geometry_type': geom_type,
                'geometry_field': geom_field,
                'color': color,
                'style_layers': style_layers,
                'fields': _field_metadata(model),
                'count': count,
            }
            if count_estimated:
                layer_entry['count_estimated'] = True
            if legend:
                layer_entry['legend'] = legend
            if is_editable(key, request.user, editable):
                # Makes the popup's Edit button and the Layers panel's ＋ appear;
                # edit_geom_type tells the editor whether to wrap drawn shapes in Multi*.
                layer_entry['editable'] = True
                layer_entry['edit_geom_type'] = field.geom_type
            layers.append(layer_entry)

            color_index += 1
    
    for key, model in WMS_REGISTRY.items() if WMS_REGISTRY else []:
        wms_app_label = key.split('.')[0]
        if allowed_app_labels is not None and wms_app_label not in allowed_app_labels:
            continue

        wms_instances = model.objects.all()

        for wms in wms_instances:
            has_time_dimension = getattr(wms, 'has_time_dimension', False)
            # A WMS configured with an API key must be fetched server-side —
            # Mapbox's raster tile source can't attach an Authorization
            # header, and the key must never reach the browser — so route
            # tile requests through weather:wms_tile_proxy instead of the
            # real WMS URL. The proxy forwards whatever querystring the
            # frontend builds, so nothing else about the tile URL changes.
            requires_proxy = bool(getattr(wms, 'api_key_setting', None))
            wms_url = (
                reverse('weather:wms_tile_proxy', args=[wms.name])
                if requires_proxy else wms.url
            )

            # A stored legend_url is a static image and fine as-is for an
            # anonymous WMS, but an authenticated one needs the same
            # Authorization header as tiles — the browser can't attach it to
            # a plain <img src>, so route GetLegendGraphic through the same
            # proxy too. If no legend_url was configured at all, derive the
            # standard GetLegendGraphic request from layers_param — most WMS
            # servers support it without needing anything KNMI-specific.
            legend_qs = f'service=WMS&request=GetLegendGraphic&version=1.3.0&format=image/png&layer={wms.layers_param}'
            if requires_proxy:
                legend_url = f"{wms_url}?{legend_qs}"
            elif wms.legend_url:
                legend_url = wms.legend_url
            else:
                separator = '&' if '?' in wms.url else '?'
                legend_url = f'{wms.url}{separator}{legend_qs}'

            layer_entry = {
                'key': f'wms-{wms.name}',
                'display_name': wms.display_name,
                'app_label': wms_app_label,  # groups it under watersupply
                'geometry_type': 'raster',
                'color': wms.color,
                'count': 'WMS',
                'layer_type': 'wms',  # ← frontend uses this
                'wms_url': wms_url,
                'wms_layers': wms.layers_param,
                'legend_url': legend_url,
                'opacity': wms.opacity,
                'has_time_dimension': has_time_dimension,
                'is_active': wms.is_active,
            }
            if has_time_dimension:
                layer_entry['time_frame_count'] = wms.time_frame_count
                layer_entry['time_refresh_minutes'] = wms.time_refresh_minutes
                layer_entry['time_endpoint'] = reverse('weather:wms_time_steps', args=[wms.name])
            layers.append(layer_entry)
            
    # Raster Registry
    for key, model in RASTER_REGISTRY.items():
        app_label, model_name = key.split('.')
        if allowed_app_labels is not None and app_label not in allowed_app_labels:
            continue

        raster_instances = without_raster_data(model.objects.all())

        for raster in raster_instances:
            if not raster.cog_path:
                continue
            layers.append(raster_layer_entry(raster))

    return JsonResponse({'layers': layers})


def raster_layer_entry(raster):
    """The layer-catalog entry of one raster row (also returned by the map's LST tool)."""
    model = type(raster)
    app_label, model_name = model._meta.app_label, model.__name__
    fallback_name = getattr(raster, 'name', None) or f'{model._meta.verbose_name} {raster.id}'
    return {
        'key': f'raster-{app_label}-{model_name}-{raster.id}',
        'display_name': raster_display_name(raster, f'{app_label}.{model_name}', fallback_name),
        'app_label': app_label,
        'model_name': model_name,
        'layer_type': 'raster',
        'raster_id': raster.id,
        'geometry_type': 'raster',
        'color': '#ff6b6b',
        'count': 1,
        'tile_url_template': f'/map/raster/{app_label}/{model_name}/tiles/?id={raster.id}',
        'opacity': getattr(raster, 'opacity', 0.7),
        'colormap': getattr(raster, 'colormap', 'viridis'),
        'rescale': getattr(raster, 'rescale', '0,40'),
    }


# Below this many rows (planner estimate) an exact ST_Extent scan is cheap
# enough, and unlike the estimate it is never stale.
ESTIMATED_EXTENT_MIN_ROWS = 100_000


def layer_extent_wgs84(model):
    """
    (west, south, east, north) of a model's layer in WGS84, or None when it has
    no rows. Shared by the map's bounds endpoint and the OGC API config
    generator (ogcapi/management/commands/ogc_config.py).

    For large tables it uses ST_EstimatedExtent, which answers from the
    planner's statistics instead of scanning the table. Those statistics are
    only as fresh as the last ANALYZE, so smaller tables (where a scan is
    cheap anyway) and tables without statistics get the exact ST_Extent.
    """
    geom_field = next(
        (f for f in model._meta.get_fields() if isinstance(f, gis_models.GeometryField)), None
    )
    if geom_field is None:
        raise ValueError(f"{model._meta.label} has no geometry field")

    table = model._meta.db_table
    to_wgs84 = (
        "SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b) "
        f"FROM (SELECT ST_Transform(ST_SetSRID(%s::box2d::geometry, {geom_field.srid}), 4326)::box2d AS b) s"
    )
    with connection.cursor() as cursor:
        extent = None
        cursor.execute("SELECT reltuples FROM pg_class WHERE oid = to_regclass(%s)", [f'"{table}"'])
        row = cursor.fetchone()
        if row and row[0] >= ESTIMATED_EXTENT_MIN_ROWS:
            try:
                with transaction.atomic():   # a failure here must not poison the fallback query
                    cursor.execute(
                        "SELECT ST_EstimatedExtent(current_schema()::text, %s, %s)::text",
                        [table, geom_field.column],
                    )
                    extent = cursor.fetchone()[0]
            except Exception:
                extent = None
        if extent is None:
            manager_filter = _manager_filter(model)
            where, params = (f"WHERE {manager_filter[0]}", manager_filter[1]) if manager_filter else ("", [])
            cursor.execute(f'SELECT ST_Extent(t."{geom_field.column}")::text FROM "{table}" t {where}', params)
            extent = cursor.fetchone()[0]
        if extent is None:
            return None

        cursor.execute(to_wgs84, [extent])
        return tuple(cursor.fetchone())


def layer_bounds(request, app_label, model_name):
    """
    Returns the bounding box of a layer in WGS84, as [[west, south], [east, north]]
    (what Mapbox GL's fitBounds takes).
    URL: /map/layers/<app_label>/<model_name>/bounds/
    """
    key = f"{app_label}.{model_name}"
    if key not in MODEL_REGISTRY:
        raise Http404(f"Model '{key}' not found in registry")
    model = MODEL_REGISTRY[key]

    if not any(isinstance(f, gis_models.GeometryField) for f in model._meta.get_fields()):
        raise Http404(f"Model '{key}' has no geometry field")

    extent = layer_extent_wgs84(model)
    if extent is None:
        return JsonResponse({'bounds': None})
    west, south, east, north = extent
    return JsonResponse({'bounds': [[west, south], [east, north]]})


# Side of the grid cells of the building mask (Map_init.js::addBuildingMask),
# in metres of the storage CRS (EPSG:28992, so the cells line up with the CBS
# 100 m grid). Small enough that a cell rarely reaches past the stored
# buildings into an area with none, large enough that a deleted building
# leaves an empty plot instead of letting the basemap's building show again.
BUILDING_MASK_CELL_M = 50
BUILDING_MASK_KEY = 'builtup.Building'


def _building_mask_sql(model, geom_field):
    """
    (sql, params): every BUILDING_MASK_CELL_M grid cell that a stored building
    touches, merged into one MultiPolygon and returned as a WGS84
    FeatureCollection (empty when there are no buildings). The cells a
    footprint's envelope spans are enumerated with generate_series, then only
    those the footprint really intersects are kept.
    """
    table = model._meta.db_table
    col = f't."{geom_field.column}"'
    srid = geom_field.srid
    sql = f"""
        WITH cells AS (
            SELECT DISTINCT cx, cy
            FROM "{table}" t,
                 generate_series(floor(ST_XMin({col}) / %(c)s)::int, floor(ST_XMax({col}) / %(c)s)::int) cx,
                 generate_series(floor(ST_YMin({col}) / %(c)s)::int, floor(ST_YMax({col}) / %(c)s)::int) cy
            WHERE {col} IS NOT NULL
              AND ST_Intersects({col}, ST_MakeEnvelope(cx * %(c)s, cy * %(c)s,
                                                       (cx + 1) * %(c)s, (cy + 1) * %(c)s, {srid}))
        ),
        mask AS (
            SELECT ST_Union(ST_MakeEnvelope(cx * %(c)s, cy * %(c)s,
                                            (cx + 1) * %(c)s, (cy + 1) * %(c)s, {srid})) AS geom
            FROM cells
        )
        SELECT json_build_object(
            'type', 'FeatureCollection',
            'features', CASE WHEN geom IS NULL THEN '[]'::json ELSE json_build_array(json_build_object(
                'type', 'Feature',
                'geometry', ST_AsGeoJSON(ST_Transform(geom, 4326), {GEOJSON_PRECISION})::json,
                'properties', json_build_object('cell_m', %(c)s)
            )) END
        )::text
        FROM mask
    """
    return sql, {'c': BUILDING_MASK_CELL_M}


def building_mask(request):
    """
    Where the database holds buildings, as merged grid cells (WGS84 GeoJSON).
    URL: /map/layers/builtup/Building/mask/

    The map draws it as a Mapbox `clip` layer above the basemap's 3D
    buildings, so those disappear wherever stored buildings (imported,
    edited or generated) are drawn instead, and stay where nothing is
    imported. Cached under the Building layer version, so every save,
    delete or import invalidates it.
    """
    from core.cache import get_cache, layer_version

    model = VECTOR_REGISTRY.get(BUILDING_MASK_KEY)
    if model is None:
        raise Http404(f"Model {BUILDING_MASK_KEY} not found in registry")
    geom_field = next(f for f in model._meta.get_fields() if isinstance(f, gis_models.GeometryField))

    cache = get_cache(GEOJSON_CACHE_ALIAS)
    cache_key = f"buildingmask:{layer_version(model)}:{BUILDING_MASK_CELL_M}"
    body = cache.get(cache_key)
    cache_status = 'HIT'
    if body is None:
        cache_status = 'MISS'
        sql, params = _building_mask_sql(model, geom_field)
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            body = cursor.fetchone()[0]
        if len(body) <= GEOJSON_CACHE_MAX_BYTES:
            cache.set(cache_key, body, GEOJSON_CACHE_TTL)

    response = HttpResponse(body, content_type='application/json')
    response['X-Cache'] = cache_status
    return response
