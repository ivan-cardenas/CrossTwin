"""What-if indicator processes: the dashboards of watersupply, housing, urban_heat and builtup.

Each process calls the app's ``views.compute_indicators`` - the same function the
dashboard panel and its sliders use - so the numbers are identical by
construction (ogcapi/tests/test_processes.py pins it). Nothing is written.
"""
import importlib

from administrative.admin_units import ADMIN_LEVELS
from administrative.calculations import population
from housing.calculations import chain as housing_chain
from urban_heat.calculations.chain import WEATHER_LIMITS
from weather.calculations import climate

from ogcapi.processes.base import CrossTwinProcessor, json_output, literal, process_metadata

LEVELS = list(ADMIN_LEVELS)


def number(low, high):
    return {'type': 'number', 'minimum': low, 'maximum': high}


def unit_inputs(with_year=True):
    inputs = {
        'level': literal('Administrative level', 'Level of the unit (default: province).',
                         {'type': 'string', 'enum': LEVELS, 'default': 'province'}),
        'location': literal('Unit name', 'Name of the unit at that level, as in the layer (for example '
                            '"Overijssel" at level "province").', {'type': 'string', 'minLength': 1}, required=True),
    }
    if with_year:
        inputs['year'] = literal('Year', 'Year of the baseline population and records.',
                                 {'type': 'integer', 'minimum': 1990, 'maximum': 2100}, required=True)
    return inputs


def population_inputs():
    return {
        'pop_scenario': literal('Population forecast variant', 'CBS forecast variant (default: median).',
                                {'type': 'string', 'enum': population.SCENARIOS, 'default': population.DEFAULT_SCENARIO}),
        'pop_growth': literal('Growth adjustment (%)', 'Adjustment of the forecast growth, percentage points.',
                              number(-population.MAX_GROWTH_ADJUST_PCT, population.MAX_GROWTH_ADJUST_PCT)),
    }


class IndicatorsProcessor(CrossTwinProcessor):
    """Base of the four: ``views_module`` holds compute_indicators; ``with_year`` its signature."""
    views_module = None
    with_year = True

    @classmethod
    def documented_functions(cls):
        views = importlib.import_module(cls.views_module)
        return [views.compute_indicators, views._get_adminUnit_data, views._build_indicators]

    def compute(self, inputs):
        views = importlib.import_module(self.views_module)
        level, location = inputs.get('level', 'province'), inputs['location']
        args = (level, location, inputs['year']) if self.with_year else (level, location)
        data, indicators = views.compute_indicators(*args, inputs)
        if data is views.MOCK_DATA:
            raise ValueError(f"Administrative unit not found: {level} '{location}'")
        result = {'level': level, 'location': location}
        if self.with_year:
            result['year'] = inputs['year']
        return {**result, 'indicators': indicators}


INDICATORS_OUTPUT = {'indicators': json_output('Indicators', 'The dashboard indicators of the unit, as the panel shows them.')}


class WaterSupplyIndicators(IndicatorsProcessor):
    views_module = 'watersupply.views'
    metadata_def = process_metadata(
        'watersupply-indicators', 'Water supply indicators',
        'What-if of the Water Supply dashboard: demand, supply, leakage, recharge and infiltration of an '
        'administrative unit, with optional consumption, rain, climate-scenario and population what-ifs. '
        'Writes nothing.',
        ['water supply', 'indicators', 'what-if'],
        {**unit_inputs(), **population_inputs(),
         'consumption': literal('Consumption (L/person/day)', 'Domestic consumption what-if.', number(1, 1000)),
         'rain_mm': literal('Rain event (mm)', 'Depth of the design rain event.', number(1, 200)),
         'treatment_eff': literal('Treatment efficiency (%)', 'Water-quality what-if.', number(50, 100)),
         'wq_sensitivity': literal('Quality sensitivity', 'Assumed % of users lost per point of non-compliance.', number(0, 20)),
         'climate': literal('KNMI\'23 scenario', 'Climate scenario (default: current climate).',
                            {'type': 'string', 'enum': list(climate.SCENARIOS), 'default': climate.CURRENT}),
         'season': literal('Season', "Groundwater season of the infiltration what-if: 'wet' (GHG) or 'dry' (GLG).",
                           {'type': 'string', 'enum': ['wet', 'dry']})},
        INDICATORS_OUTPUT,
        {'inputs': {'level': 'province', 'location': 'Overijssel', 'year': 2025, 'consumption': 120}})


class HousingIndicators(IndicatorsProcessor):
    views_module = 'housing.views'
    metadata_def = process_metadata(
        'housing-indicators', 'Housing indicators',
        'What-if of the Housing dashboard: stock, households, affordability and modelled prices of an '
        'administrative unit, with household-size, mortgage-rate and price-growth what-ifs. Writes nothing.',
        ['housing', 'indicators', 'what-if'],
        {**unit_inputs(), **population_inputs(),
         'household_size': literal('Household size', 'Persons per household.',
                                   number(housing_chain.SIZE_MIN, housing_chain.SIZE_MAX)),
         'alone_pct': literal('Living alone (%)', 'Share of one-person households.',
                              number(housing_chain.ALONE_MIN, housing_chain.ALONE_MAX)),
         'mortgage_rate': literal('Mortgage rate (%/year)', 'Interest rate what-if.',
                                  number(housing_chain.MORTGAGE_RATE_MIN, housing_chain.MORTGAGE_RATE_MAX)),
         'hpi_long_run': literal('Long-run price growth (%/year)', 'House price index growth what-if.',
                                 number(housing_chain.HPI_LONG_RUN_MIN, housing_chain.HPI_LONG_RUN_MAX))},
        INDICATORS_OUTPUT,
        {'inputs': {'level': 'city', 'location': 'Enschede', 'year': 2025, 'mortgage_rate': 4.0}})


class UrbanHeatIndicators(IndicatorsProcessor):
    views_module = 'urban_heat.views'
    with_year = False
    metadata_def = process_metadata(
        'urban-heat-indicators', 'Urban heat indicators',
        'What-if of the Urban Heat dashboard: vegetation, heat stress and cooling of an administrative unit, '
        'with weather and climate-scenario what-ifs. Writes nothing.',
        ['urban heat', 'indicators', 'what-if'],
        {**unit_inputs(with_year=False),
         **{name: literal(label, f'Weather what-if, {unit}.', number(*WEATHER_LIMITS[name]))
            for name, label, unit in (('ta_c', 'Air temperature', 'degC'), ('rh_pct', 'Relative humidity', '%'),
                                      ('wind_ms', 'Wind speed', 'm/s'), ('kdown_wm2', 'Shortwave radiation', 'W/m2'))},
         'climate': literal("KNMI'23 scenario", 'Climate scenario (default: current climate).',
                            {'type': 'string', 'enum': list(climate.SCENARIOS), 'default': climate.CURRENT}),
         'climate_heat': literal('Heat mode', 'Which heat conditions the scenario applies to (default: average); '
                                 "the dashboard's `climate_heat` parameter.",
                                 {'type': 'string', 'enum': list(climate.HEAT_MODES), 'default': climate.HEAT_AVERAGE}),
         'vegetation_pct': literal('Vegetation (%)', 'Replaces the vegetation cover shown in the result (the '
                                   'slider value). Display only: the derived heat indicators are not recomputed from it.',
                                   number(0, 100))},
        INDICATORS_OUTPUT,
        {'inputs': {'level': 'city', 'location': 'Enschede', 'ta_c': 35, 'climate': '2050_Hd',
                    'climate_heat': 'warmest'}})


class BuiltupIndicators(IndicatorsProcessor):
    views_module = 'builtup.views'
    metadata_def = process_metadata(
        'builtup-indicators', 'Built-up indicators',
        'What-if of the Built-up dashboard: building stock, density, green space and accessibility of an '
        'administrative unit, with an added-green what-if. Writes nothing.',
        ['built environment', 'indicators', 'what-if'],
        {**unit_inputs(), **population_inputs(),
         'green_added_ha': literal('Added green space (ha)', 'Park area added on top of the stored parks.',
                                   {'type': 'number', 'minimum': 0})},
        INDICATORS_OUTPUT,
        {'inputs': {'level': 'city', 'location': 'Enschede', 'year': 2025, 'green_added_ha': 5}})
