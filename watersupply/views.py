from django.shortcuts import get_object_or_404, render
from django.http import JsonResponse, Http404
from django.core.serializers import serialize
from django.contrib.gis.db import models as gis_models
from django.db import connection
from django.db.models import Sum, Avg
from django.apps import apps

from .models import *
from administrative.admin_units import neighborhoods_within
from .calculations import chain, collection
from .calculations.opex import opex_total_EUR
from administrative.admin_units import resolve_admin_unit
from administrative.calculations.population import DEFAULT_SCENARIO, get_population, is_extrapolated, population_params
from .calculations.indicators import (
    _get_consumption_capita,
    consumption_data_years,
    calculate_supply_security,
    calculate_total_extraction,
    calculate_total_production_day,
    calculate_energy_consumption,
    calculate_co2_emission,
    calculate_water_quality,
    calculate_collection_ratio,
    calculate_opex_recovery,
    calculate_coverage,
    calculate_nrw,
    calculate_available_freshwater,
    calculate_drought_area,
    calculate_infiltration,
)
from weather.calculations import climate
from physicalEnv.calculations.soil import DEFAULT_SEASON, SEASONS, SOIL_GROUP_ORDER, SOIL_GROUPS, summarize_infiltration
from django.contrib.gis.db.models.functions import Intersection, Length
from django.contrib.gis.measure import D

# ── constants ─────────────────────────────────────────────────────────
MAX_CONSUMPTION   = 300
RAIN_MM_DEFAULT   = 25     # design rain event of the infiltration what-if, mm

# ── shared helper ─────────────────────────────────────────────────────
def _get_adminUnit_data(level, location, year, pop_scenario=DEFAULT_SCENARIO, pop_growth=0.0, season=DEFAULT_SEASON):
    """
    Fetch all fixed DB values for an administrative unit/year. Returns a dict.

    `population` is the projected population for `year` (CBS forecast variant
    `pop_scenario` plus `pop_growth` % extra growth per year); without imported
    projections it equals the current population.
    DAG edges: Population_Growth -> Total_Population -> Total_Water_Demand
    """
    adminUnit = resolve_admin_unit(level, location)
    if adminUnit is None:
        return None

    imported_water_m3_yr = (
        ImportedWater.objects.filter(is_active=True)
        .aggregate(total=Sum('quantity_m3_d'))['total'] or 0
    ) * 365

    available_water_Mm3 = calculate_available_freshwater(adminUnit)

    network_length = (
        PipeNetwork.objects
        .filter(geom__intersects=adminUnit.geom)
        .annotate(clipped=Intersection('geom', adminUnit.geom))
        .annotate(clipped_length=Length('clipped'))
        .aggregate(total=Sum('clipped_length'))['total']
    )

    demand_m3_d, supply_m3_d, supply_security = calculate_supply_security(adminUnit, year)

    # OPEX per m3 of the supply system (watersupply/calculations/opex.py, the same sum as the stored OPEX
    # record): the unit's OPEX is what its demand costs at that unit price. Without cost data the mean opex
    # of the active wells.
    avg_opex_m3 = (
        ExtractionWater.objects.filter(is_active=True, opex_EUR_m3__isnull=False)
        .aggregate(avg=Avg('opex_EUR_m3'))['avg'] or 0
    )
    system_opex, system_volume = opex_total_EUR(year)
    opex_unitary = system_opex / system_volume if system_opex > 0 and system_volume else avg_opex_m3
    opex_total = (demand_m3_d or 0) * 365 * opex_unitary

    # NRW breakdown
    nrw = calculate_nrw(year, adminUnit)

    # Energy & emissions (DAG: Total_Extraction → Energy_Consumption, CO2_Emission)
    energy_kwh_day = calculate_energy_consumption(adminUnit)
    co2_kg_day = calculate_co2_emission(adminUnit)

    # Water quality (DAG: Samples_Taken → Samples_WQ → User_Acceptance_WS)
    water_quality = calculate_water_quality(year)

    # Collection ratio (DAG: Metered_Res_Water → CollectionRatio)
    collection_ratio = calculate_collection_ratio(adminUnit, year)
    assumed_meters = collection.assumed_meters(neighborhoods_within(adminUnit), year)['installed']

    # OPEX recovery (DAG: OPEX → OPEX_Recovery)
    opex_recovery = calculate_opex_recovery(year, adminUnit)

    # Coverage (DAG: Network → Coverage_WS_Area → NumberUsers → Coverage_WS)
    coverage = calculate_coverage(adminUnit)

    # Drought (DAG: Total_Extraction → Area_Drought)
    drought = calculate_drought_area(adminUnit, year)

    # Total extraction (DAG: Available_FW → Total_Extraction)
    extraction_m3_d = calculate_total_extraction(adminUnit)

    # Infiltration (DAG: LandCover, Soil_Type → Infiltration)
    infiltration = {**calculate_infiltration(adminUnit, season), 'season': season}

    return {
        'province':             adminUnit,
        'population':           get_population(adminUnit, year, pop_scenario, pop_growth),
        'population_extrapolated': is_extrapolated(adminUnit, year),
        'consumption_capita':   _get_consumption_capita(adminUnit, year),
        # years the consumption comes from, when not `year` itself (closest earlier survey)
        'consumption_years':    [y for y in consumption_data_years(adminUnit, year) if y != year],
        'demand_m3_d':          demand_m3_d,
        'supply_m3_d':          supply_m3_d,
        'supply_security':      supply_security,
        'imported_water_m3_yr': imported_water_m3_yr,
        'available_water_Mm3':  available_water_Mm3,
        'opex_total':           opex_total,
        'opex_unitary':         opex_unitary,
        'year':                 year,
        'network_length':       network_length.km if network_length else 0,
        'nrw_m3_d':             nrw['total_nrw_m3_d'],
        'apparent_losses_m3_d': nrw['apparent_losses_m3_d'],
        'real_losses_m3_d':     nrw['real_losses_m3_d'],
        'ili':                  nrw['ili'],
        'uarl_reliable':        nrw['uarl_reliable'],
        # ── New DAG-derived fields ──
        'extraction_m3_d':      extraction_m3_d,
        'energy_kwh_day':       energy_kwh_day,
        'co2_kg_day':           co2_kg_day,
        'water_quality':        water_quality,
        'collection_ratio':     collection_ratio,
        'assumed_meters':       assumed_meters,
        'opex_recovery':        opex_recovery,
        'coverage':             coverage,
        'drought':              drought,
        'infiltration':         infiltration,
    }

_MOCK_OPEX_M3 = 0.07  # EUR/m3
_MOCK_SUPPLY_M3_D = 20_000

MOCK_DATA = {
    'province':             type('Province', (), {'ProvinceName': 'Demo', 'currentPopulation': 500_000})(),
    'population':           500_000,
    'consumption_capita':   100,
    'supply_m3_d':          _MOCK_SUPPLY_M3_D,
    'imported_water_m3_yr': 50,
    'available_water_Mm3':  100,
    'opex_total':           _MOCK_SUPPLY_M3_D * 365 * _MOCK_OPEX_M3,
    'network_length':       5_000,
    'nrw_m3_d':             3_200,
    'apparent_losses_m3_d': 1_200,
    'real_losses_m3_d':     2_000,
    'ili':                  3.5,
    'uarl_reliable':        True,
    'extraction_m3_d':      18_000,
    'energy_kwh_day':       4_500,
    'co2_kg_day':           2_250,
    'water_quality':        {
        'samples_taken': 120, 'samples_ok': 114,
        'compliance_pct': 95.0, 'treatment_efficiency': 98.5,
        'acceptance_rate': 92.0,
    },
    'collection_ratio':     85.0,
    'opex_recovery':        {
        'revenue_EUR': 380_000, 'total_opex_EUR': 511_000,
        'recovery_pct': 74.4,
    },
    'coverage':             {
        'covered_area_km2': 42.5, 'households_covered': 4_200,
        'households_total': 5_000, 'coverage_pct': 84.0,
        'urban_area_km2': 30.0, 'uncovered_urban_km2': 1.8, 'uncovered_urban_pct': 6.0,
    },
    'drought':              {'total_area_km2': 12.3, 'max_sensibility': 2},
    'infiltration':         {
        'composition': [
            ('A', 'urban fabric', 6e6), ('A', 'pastures', 4e6), ('A', 'broad-leaved forest', 3e6),
            ('B', 'arable land', 2e6), ('D', 'pastures', 3e6), ('D', 'urban fabric', 1e6),
        ],
        'soil_groups_m2': {'A': 13e6, 'B': 2e6, 'D': 4e6},
        'shallow_groundwater_m2': 1e6,
        # ~795 mm of rain (200 dry days, 140 of 3 mm, 25 of 15 mm), Makkink ET ~560 mm
        'water_balance': {
            'station': 'Demo', 'year': 2025,
            'daily_rain_mm': [0.0] * 200 + [3.0] * 140 + [15.0] * 25, 'et_ref_mm': 560.0,
        },
    },
}

# ── shared calculation ────────────────────────────────────────────────
def _recharge_indicators(infiltration, area_m2, climate_key=climate.CURRENT):
    """
    Yearly groundwater recharge of the unit: the same water balance that
    AvailableFreshWater.save() stores (chain.recharge_depth_cm_yr), over the
    unit's soil x land cover and the nearest station's latest complete year.
    The rain-event slider does not enter; the season switch does, through the
    composition (the stored value uses the wet season, the default).

    A KNMI'23 climate scenario (`climate_key`, weather/calculations/climate.py)
    scales each day's rain by its season's precipitation change and the
    year's Makkink ET by its change (delta-change; what-if, never stored).
    The current climate equals the stored value.

    DAG edges:  Meteorology -> Available_FW
                LandCover   -> Infiltration -> Available_FW
                Soil_Type   -> Infiltration -> Available_FW
                Climate_Change -> Meteorology (scenario what-if)
    """
    met = infiltration.get('water_balance')
    balance = chain.scenario_water_balance(met, infiltration.get('composition', []), climate_key)
    if not balance:
        return {'recharge_mm_yr': None}
    rain = balance['rain_mm']

    def share(key):
        return round(balance[key] / rain * 100, 1) if rain else 0

    return {
        'recharge_mm_yr':        round(balance['recharge_mm']),
        'recharge_Mm3_yr':       round(chain.recharge_Mm3_yr(balance['recharge_mm'] / 10, area_m2), 2),
        'recharge_rain_mm_yr':   round(rain),
        'recharge_runoff_mm_yr': round(balance['runoff_mm']),
        'recharge_et_mm_yr':     round(balance['et_mm']),
        # shares of the year's rain, for the stacked bar (sum to 100)
        'recharge_pct':          share('recharge_mm'),
        'recharge_runoff_pct':   share('runoff_mm'),
        'recharge_et_pct':       share('et_mm'),
        'recharge_station':      met['station'],
        'recharge_year':         met['year'],
    }


def _infiltration_indicators(infiltration, rain_mm, climate_key=climate.CURRENT):
    """SCS infiltration of a rain event of `rain_mm` over the unit's soil x land cover."""
    scs = summarize_infiltration(infiltration.get('composition', []), rain_mm)
    groups = infiltration.get('soil_groups_m2', {})
    soil_total = sum(a for g, a in groups.items() if g) or 0
    coefficient = scs['infiltration_coefficient']
    shallow_m2 = infiltration.get('shallow_groundwater_m2', 0)
    drained_m2 = infiltration.get('drained_shallow_m2', 0)
    season = infiltration.get('season', DEFAULT_SEASON)
    classified_m2 = scs['classified_m2']
    return {
        **_recharge_indicators(infiltration, classified_m2, climate_key),
        # the rain event: depth that runs off (comparable across units of any size)
        'event_runoff_mm':           round(scs['runoff_m3'] / classified_m2 * 1000, 1) if classified_m2 else None,
        'rain_mm':                   rain_mm,
        'season':                    season,
        'groundwater_statistic':     SEASONS[season]['statistic'],
        'curve_number':              scs['curve_number'],
        'infiltration_pct':          round(coefficient * 100, 1) if coefficient is not None else None,
        'infiltrated_m3':            round(scs['infiltrated_m3']),
        'runoff_m3':                 round(scs['runoff_m3']),
        'infiltration_classified_km2': round(scs['classified_m2'] / 1e6, 2),
        'infiltration_unclassified_km2': round(scs['unclassified_m2'] / 1e6, 2),
        # share of the soil x land cover area moved to group D by the season's
        # groundwater < 60 cm (undrained land), and the share over shallow
        # groundwater that kept its texture group because it is drained
        'shallow_groundwater_pct': round(shallow_m2 / scs['classified_m2'] * 100, 1) if scs['classified_m2'] else 0,
        'drained_shallow_pct':     round(drained_m2 / scs['classified_m2'] * 100, 1) if scs['classified_m2'] else 0,
        # soil groups present in the unit, with their final infiltration rate range
        'soil_groups': [
            {
                'group': g,
                'pct': round(groups.get(g, 0) / soil_total * 100, 1),
                'min_mm_h': SOIL_GROUPS[g]['min_mm_h'],
                'max_mm_h': SOIL_GROUPS[g]['max_mm_h'],
                'texture': SOIL_GROUPS[g]['texture'],
            }
            for g in SOIL_GROUP_ORDER if soil_total and groups.get(g)
        ],
    }


def _climate_indicators(climate_key, observed_year=None):
    """
    The KNMI'23 scenario applied to the panel's rain and recharge (display
    data): the changes added to the station year `observed_year` (minus what
    that year already holds); the rain event keeps the full change (a design value).
    """
    scenario = climate.describe(climate_key)
    if not scenario['active']:
        return {'climate': scenario}
    year = climate.deltas(climate_key, 'year', observed_year)
    summer = climate.deltas(climate_key, 'summer', observed_year)
    winter = climate.deltas(climate_key, 'winter', observed_year)
    return {
        'climate': scenario,
        'climate_observed_year': observed_year,
        'climate_rain_event_pct': climate.deltas(climate_key, 'summer')['rain_1d_10y_pct'],
        'climate_precip_summer_pct': summer['precip_pct'],
        'climate_precip_winter_pct': winter['precip_pct'],
        'climate_precip_year_pct': year['precip_pct'],
        'climate_et_pct': year['et_pct'],
    }


def _quality_whatif(data, treatment_eff=None, sensitivity=None):
    """
    The water-quality game: treatment efficiency -> samples meeting the standards -> user acceptance -> collection
    ratio and revenue. Relative to the observed baseline, so with the sliders untouched the collection and the
    recovery equal the stored ones. Dashboard only, nothing is written.

    DAG edges: WT_Efficiency -> Samples_WQ -> User_Acceptance_WS -> CollectionRatio -> OPEX_Recovery
    """
    wq = data.get('water_quality', {})
    base_eff = wq.get('treatment_efficiency') or chain.DEFAULT_TREATMENT_EFFICIENCY_PCT
    observed = wq.get('compliance_pct')
    base_compliance = chain.DEFAULT_WQ_COMPLIANCE_PCT if observed is None else observed
    eff = base_eff if treatment_eff is None else treatment_eff
    sensitivity = chain.DEFAULT_WQ_SENSITIVITY if sensitivity is None else sensitivity

    compliance = chain.compliance_pct_at_efficiency(base_compliance, base_eff, eff)
    acceptance = chain.user_acceptance_share(compliance, sensitivity)
    factor = chain.acceptance_collection_factor(
        acceptance, chain.user_acceptance_share(base_compliance, sensitivity))

    ratio = data.get('collection_ratio')
    if ratio:
        factor = min(factor, 100.0 / ratio)   # no more than every meter pays
    recovery = data.get('opex_recovery', {})
    revenue = (recovery.get('revenue_EUR') or 0) * factor
    total_opex = recovery.get('total_opex_EUR')
    return {
        'wq_treatment_eff':     round(eff, 1),
        'wq_sensitivity':       sensitivity,
        'wq_compliance_pct':    round(compliance, 1),
        'wq_acceptance_pct':    round(acceptance * 100, 1),
        'wq_baseline_assumed':  observed is None or not wq.get('treatment_efficiency'),
        'collection_ratio':     None if ratio is None else round(ratio * factor, 1),
        'opex_revenue_EUR':     round(revenue, 2),
        'opex_recovery_pct':    round(revenue / total_opex * 100, 1) if total_opex else recovery.get('recovery_pct'),
    }


def _build_indicators(data, consumption_override=None, rain_mm=None, climate_key=climate.CURRENT,
                      treatment_eff=None, wq_sensitivity=None):
    """
    Pure function: takes DB data dict, returns indicators dict.

    `rain_mm` is the Rain Event slider; without it the design event
    (RAIN_MM_DEFAULT) of the climate scenario `climate_key` is used.
    """
    climate_key = climate.normalize(climate_key)
    if rain_mm is None:
        rain_mm = climate.design_rain_mm(RAIN_MM_DEFAULT, climate_key)
    consumption  = (consumption_override or data['consumption_capita'])
    # Same chain as the stored records (watersupply/calculations/chain.py), fed with the
    # request's population what-if instead of the baseline projection.
    demand_m3_d  = chain.demand_m3_d(consumption, data['population'])
    residential_m3_d = chain.residential_demand_m3_d(consumption, data['population'])
    supply_m3_d  = data['supply_m3_d']
    # OPEX = the unit's demand x the system's OPEX per m3; a consumption or population what-if moves the
    # demand and, through the demand-driven wells, the unit price (compute_indicators).
    opex_unitary = data.get('opex_unitary_whatif', data.get('opex_unitary'))
    opex_total   = demand_m3_d * 365 * opex_unitary if opex_unitary is not None else data['opex_total']

    demand_Mm3_yr  = demand_m3_d  * 365 / 1_000_000
    supply_Mm3_yr  = supply_m3_d  * 365 / 1_000_000
    # Supply and demand share one scale (the larger of the two) so their bars compare
    balance_scale  = max(supply_Mm3_yr, demand_Mm3_yr)

    service_time = chain.service_time_hours(supply_m3_d, demand_m3_d)

    # NRW as percentage of supply
    nrw_m3_d = data.get('nrw_m3_d', 0)
    nrw_percent = round(nrw_m3_d / supply_m3_d * 100, 1) if supply_m3_d else 0

    # Water quality
    wq = data.get('water_quality', {})
    # Coverage
    cov = data.get('coverage', {})
    # Water-quality game: moves the collection ratio and with it the revenue
    quality = _quality_whatif(data, treatment_eff, wq_sensitivity)
    # Drought
    drought = data.get('drought', {})

    return {
        # ── Existing indicators ──
        'population':            data['population'],
        'population_extrapolated': data.get('population_extrapolated', False),
        'consumption_capita':    consumption,
        # shown next to the slider while it still holds the stored value
        'consumption_years':     [] if consumption_override else data.get('consumption_years', []),
        'consumption_percent':   min(consumption / MAX_CONSUMPTION * 100, 100),
        'total_supply_Mm3':      round(supply_Mm3_yr, 2),
        'total_demand_Mm3':      round(demand_Mm3_yr, 2),
        'supply_m3_d':           round(supply_m3_d),
        'demand_m3_d':           round(demand_m3_d),
        'residential_demand_m3_d': round(residential_m3_d),
        'small_business_demand_m3_d': round(demand_m3_d - residential_m3_d),
        'small_business_factor': chain.SMALL_BUSINESS_DEMAND_FACTOR,
        'supply_bar_pct':        round(supply_Mm3_yr / balance_scale * 100, 1) if balance_scale else 0,
        'demand_bar_pct':        round(demand_Mm3_yr / balance_scale * 100, 1) if balance_scale else 0,
        'balance_Mm3':           round(supply_Mm3_yr - demand_Mm3_yr, 2),
        'balance_abs_Mm3':       round(abs(supply_Mm3_yr - demand_Mm3_yr), 2),
        'supply_security':       chain.supply_security_pct(supply_m3_d, demand_m3_d),
        'service_time':          service_time,
        'service_time_percent':  round(service_time / chain.SERVICE_HOURS_MAX * 100, 1),
        'network_length':        data['network_length'],
        'opex':                  f"{opex_total:,.0f}",
        # share of the unit's OPEX the metered revenue covers (no reference budget is known); None without revenue
        'opex_covered_percent':  (round(min(quality['opex_revenue_EUR'] / opex_total * 100, 100), 1)
                                  if data.get('opex_recovery', {}).get('revenue_EUR') and opex_total else None),
        'nrw_m3_d':              round(nrw_m3_d, 1),
        'nrw_percent':           nrw_percent,
        'apparent_losses_m3_d':  round(data.get('apparent_losses_m3_d', 0), 1),
        'real_losses_m3_d':      round(data.get('real_losses_m3_d', 0), 1),
        'ili':                   data.get('ili'),
        'uarl_reliable':         data.get('uarl_reliable', False),
        # ── New DAG indicators ──
        'extraction_m3_d':       round(data.get('extraction_m3_d', 0), 1),
        'energy_kwh_day':        round(data.get('energy_kwh_day', 0), 1),
        'co2_kg_day':            round(data.get('co2_kg_day', 0), 1),
        'co2_ton_yr':            round(data.get('co2_kg_day', 0) * 365 / 1000, 2),
        # Water quality
        'samples_taken':         wq.get('samples_taken', 0),
        'samples_ok':            wq.get('samples_ok', 0),
        'compliance_pct':        wq.get('compliance_pct'),
        'treatment_efficiency':  wq.get('treatment_efficiency'),
        'acceptance_rate':       wq.get('acceptance_rate'),
        # Quality game, collection & recovery
        **quality,
        'assumed_meters':        data.get('assumed_meters', 0),
        # Coverage
        'covered_area_km2':      cov.get('covered_area_km2', 0),
        'households_covered':    cov.get('households_covered', 0),
        'households_total':      cov.get('households_total', 0),
        'population_served':     cov.get('population_served'),
        'population_total':      cov.get('population_total'),
        'coverage_pct':          cov.get('coverage_pct'),
        'urban_area_km2':        cov.get('urban_area_km2'),
        'uncovered_urban_km2':   cov.get('uncovered_urban_km2'),
        'uncovered_urban_pct':   cov.get('uncovered_urban_pct'),
        # Drought
        'drought_area_km2':      drought.get('total_area_km2', 0),
        'drought_sensibility':   drought.get('max_sensibility', 0),
        # Infiltration (SCS Curve Number, rain-event what-if)
        **_infiltration_indicators(data.get('infiltration', {}), rain_mm, climate_key),
        **_climate_indicators(climate_key, ((data.get('infiltration') or {}).get('water_balance') or {}).get('year')),
    }


# ── views ─────────────────────────────────────────────────────────────
def _population_context(pop_scenario, pop_growth, climate_key=climate.CURRENT):
    """Template context that lets the panel's own controls keep the population and climate what-ifs."""
    return {'pop_scenario': pop_scenario, 'pop_growth': pop_growth, 'climate_key': climate_key}


def _climate_param(params):
    """KNMI'23 scenario of the Scenarios panel (`?climate=2050_Hd`); the current climate when absent or invalid."""
    return climate.normalize(params.get('climate'))


def _season_param(params):
    """Season of the infiltration what-if ('wet' = GHG, 'dry' = GLG); the default when absent or invalid."""
    season = params.get('season')
    return season if season in SEASONS else DEFAULT_SEASON


def compute_indicators(level, location, year, params, default_consumption=None):
    """
    (data, indicators) of one unit and year for the query `params` (population,
    climate and season what-ifs, `consumption`, `rain_mm`; any mapping with .get).
    The one entry point of the panel views and the OGC process
    (ogcapi/processes/indicators.py), so both return the same numbers. Writes nothing.
    """
    pop_scenario, pop_growth = population_params(params)
    data = _get_adminUnit_data(level, location, year, pop_scenario, pop_growth, _season_param(params))
    if data is None:
        data = MOCK_DATA
    try:
        consumption = float(params.get('consumption'))
    except (TypeError, ValueError):
        consumption = default_consumption
    data = _with_opex_whatif(data, consumption)
    indicators = _build_indicators(
        data, consumption_override=consumption, rain_mm=_rain_param(params), climate_key=_climate_param(params),
        treatment_eff=_bounded_param(params, 'treatment_eff', 50.0, 100.0),
        wq_sensitivity=_bounded_param(params, 'wq_sensitivity', 0.0, 20.0))
    return data, indicators


def _with_opex_whatif(data, consumption_override):
    """
    `data` with the volume-driven values of the what-if (consumption slider, population dock) in place of
    the stored ones: the extra demand is asked of the wells on the estimated basis within their limits
    (extraction.plan_allocation), then the unit's supply and extraction (calculate_total_production_day),
    pump energy and CO2 (calculate_energy_consumption, calculate_co2_emission) and the system's OPEX per
    m3 (`opex_unitary_whatif`, opex.opex_total_EUR) are redone with those volumes. Nothing is written.
    Unchanged when the demand equals the stored one.

    DAG edges: Total_Water_Demand -> Total_Extraction -> Total_Water_Prod / Energy_Consumption /
               CO2_Emission / OPEX
    """
    if data.get('opex_unitary') is None or data.get('year') is None:
        return data
    consumption = consumption_override or data['consumption_capita']
    delta_m3_d = chain.demand_m3_d(consumption, data['population']) - data['demand_m3_d']
    if abs(delta_m3_d) < 1:
        return data
    from .calculations.extraction import plan_allocation

    plan = plan_allocation(delta_m3_d * 365 / 1e6)
    if plan is None:
        return data
    out = {**data}
    total, volume = opex_total_EUR(data['year'], volumes=plan)
    if total > 0 and volume:
        out['opex_unitary_whatif'] = total / volume
    unit = data.get('province')
    if unit is not None and plan:
        # the volumes the wells pump change the unit's supply, pump energy and emissions
        out['supply_m3_d'] = calculate_total_production_day(unit, plan)
        out['extraction_m3_d'] = calculate_total_extraction(unit, plan)
        out['energy_kwh_day'] = calculate_energy_consumption(unit, plan)
        out['co2_kg_day'] = calculate_co2_emission(unit, plan)
    return out


def water_indicators(request, level, location, year):
    from core import whatif_state

    # the visitor's remembered slider positions apply where the request does not give them
    params = whatif_state.params(request)
    pop_scenario, pop_growth = population_params(params)
    climate_key = _climate_param(params)
    data, indicators = compute_indicators(level, location, year, params)

    context = {
        'Province':   data['province'],
        'level':      level,
        'location':   location,
        'year':       year,
        'indicators': indicators,
        **_extraction_context(request, level, location),
        **_population_context(pop_scenario, pop_growth, climate_key),
    }

    if request.headers.get('HX-Request'):
        return render(request, 'watersupply/partials/indicators_panel.html', context)
    return render(request, 'watersupply/water_indicators.html', context)


def _rain_param(params):
    """Rain depth (mm) of the infiltration what-if; None (the scenario's design event) when absent or invalid."""
    try:
        return min(max(float(params['rain_mm']), 1.0), 200.0)
    except (KeyError, TypeError, ValueError):
        return None


def _bounded_param(params, name, low, high):
    """A slider value clamped to its range; None when absent or not a number."""
    try:
        value = float(params[name])
    except (KeyError, TypeError, ValueError):
        return None
    return min(max(value, low), high) if value == value else None


def recalculate_indicators(request, level, location, year):
    from core import whatif_state

    params = whatif_state.params(request)   # remembers the slider: the Population panel prices water at it
    _, indicators = compute_indicators(level, location, year, params, default_consumption=120.0)

    return render(request, 'watersupply/partials/indicators_grid.html', {'indicators': indicators})


def unserved_homes(request):
    """
    Map layer of the homes no pipe reaches (residents outside the service
    buffer; the complement of UsersLocation.populationServed), as WGS84
    GeoJSON points. `?bbox=minLng,minLat,maxLng,maxLat` limits it to the view.
    """
    from django.http import HttpResponse

    from core.http import problem
    from mainMap.views import _parse_bbox
    from .calculations.users import unserved_properties

    bbox = None
    if request.GET.get('bbox'):
        try:
            bbox = _parse_bbox(request.GET['bbox'])
        except ValueError as exc:
            return problem(400, exc)
    return HttpResponse(unserved_properties(bbox), content_type='application/json')


# -- extraction tab: the utility's figures per well ----------------------------
# Water utilities know their actual extraction. The Extraction tab lists the
# wells of the unit with the actual figure, the demand-driven estimate, the
# permit and the pump capacity; staff edit them in place and switch a well (or
# all wells of the unit) between the actual and the estimated extraction.
# Saves go through the model, so production, OPEX and supply security follow.

def _extraction_context(request, level, location):
    unit = resolve_admin_unit(level, location)
    wells = (ExtractionWater.objects.filter(is_active=True, geom__intersects=unit.geom)
             .order_by('stationName', 'pk') if unit is not None else ExtractionWater.objects.none())
    wells = list(wells)
    from .calculations.extraction import well_limit
    for well in wells:
        well.limit_Mm3_yr = well_limit(well)
    return {'wells': wells, 'level': level, 'location': location,
            'can_edit_wells': request.user.is_staff}


def _extraction_list(request, level, location, message=None, status=200):
    context = _extraction_context(request, level, location)
    context['extraction_message'] = message
    return render(request, 'watersupply/partials/extraction_list.html', context, status=status)


def extraction_wells(request, level, location):
    """The Extraction tab's list of the unit's wells (partial)."""
    return _extraction_list(request, level, location)


def extraction_well_edit(request, level, location, pk):
    """GET: the inline form of one well; POST (staff): save it and return the list."""
    from .forms import ExtractionWellForm

    well = ExtractionWater.objects.filter(pk=pk).first()
    if well is None:
        return _extraction_list(request, level, location, f"Well {pk} does not exist.", status=404)
    if not request.user.is_staff:
        return _extraction_list(request, level, location, "Log in as a staff user to edit extraction data.", status=403)
    form = ExtractionWellForm(request.POST or None, instance=well)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return _extraction_list(request, level, location, f"Saved “{well.stationName}”.")
    return render(request, 'watersupply/partials/extraction_form.html',
                  {'form': form, 'well': well, 'level': level, 'location': location},
                  status=400 if request.method == 'POST' else 200)


def extraction_basis(request, level, location):
    """POST (staff): put every well of the unit on the actual or the estimated extraction."""
    from .signals import deferred_water_refresh

    if request.method != 'POST':
        return _extraction_list(request, level, location, "Use the buttons of the Extraction tab.", status=405)
    if not request.user.is_staff:
        return _extraction_list(request, level, location, "Log in as a staff user to edit extraction data.", status=403)
    basis = request.POST.get('basis')
    if basis not in ExtractionWater.ExtractionBasis.values:
        return _extraction_list(request, level, location, "Unknown extraction basis.", status=400)
    wells = _extraction_context(request, level, location)['wells']
    with deferred_water_refresh():
        for well in wells:
            if well.extraction_basis != basis:
                well.extraction_basis = basis
                well.save()
    return _extraction_list(request, level, location,
                            f"{len(wells)} well(s) now use the {ExtractionWater.ExtractionBasis(basis).label.lower()} extraction.")
