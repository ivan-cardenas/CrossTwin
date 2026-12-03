"""Climate-effects process: the Scenarios panel's table (current climate vs a KNMI'23 scenario)."""
from administrative.calculations import population
from weather.calculations import climate

from ogcapi.processes.base import CrossTwinProcessor, json_output, literal, process_metadata
from ogcapi.processes.indicators import LEVELS, number


class ClimateEffects(CrossTwinProcessor):
    metadata_def = process_metadata(
        'climate-effects', 'Climate effects',
        "Effects of a KNMI'23 climate scenario on the water supply and urban heat indicators of a unit: the "
        "current climate with the 2025 population against the scenario with its horizon year's population. "
        'Writes nothing.',
        ['climate', 'KNMI23', 'scenario', 'what-if'],
        {'climate': literal("KNMI'23 scenario", 'The scenario to compare with the current climate.',
                            {'type': 'string', 'enum': [k for k in climate.SCENARIOS if k != climate.CURRENT]},
                            required=True),
         'heat': literal('Heat mode', 'Heat conditions (default: average).',
                         {'type': 'string', 'enum': list(climate.HEAT_MODES), 'default': climate.HEAT_AVERAGE}),
         'level': literal('Administrative level', 'Level of the unit (default: province).',
                          {'type': 'string', 'enum': LEVELS, 'default': 'province'}),
         'location': literal('Unit name', 'Name of the unit at that level.', {'type': 'string', 'minLength': 1},
                             required=True),
         'pop_scenario': literal('Population forecast variant', 'CBS forecast variant (default: median).',
                                 {'type': 'string', 'enum': population.SCENARIOS}),
         'pop_growth': literal('Growth adjustment (%)', 'Adjustment of the forecast growth.',
                               number(-population.MAX_GROWTH_ADJUST_PCT, population.MAX_GROWTH_ADJUST_PCT))},
        {'effects': json_output('Effects', 'One row per indicator with the current value, the scenario value and the change.')},
        {'inputs': {'climate': '2050_Hd', 'level': 'city', 'location': 'Enschede'}})

    @classmethod
    def documented_functions(cls):
        from mainMap import views
        return [views.climate_effects, views.compute_climate_effects]

    def compute(self, inputs):
        from mainMap.views import compute_climate_effects

        context = compute_climate_effects(inputs)
        if context.pop('using_mock'):
            raise ValueError(f"Administrative unit not found: {inputs.get('level', 'province')} '{inputs['location']}'")
        return {'effects': context}
