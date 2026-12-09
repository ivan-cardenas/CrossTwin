"""
Population indicator panel (the "Population" lens): who lives in the unit and what they earn and spend.

Income (housing: CBS standardised disposable income per neighborhood, its history and trend), household expenses on
energy (Energy: CBS gas and electricity use per dwelling x CBS consumer tariffs) and water (watersupply: consumption per
person x the metered tariff), and the demographic profile (administrative: age, households, benefits). The panel lives
in mainMap because it reads several sectors; the equations are the sectors' own chain.py functions. Writes nothing.

URL: /map/population/indicators/<level>/<location>/<year>/?pop_scenario=&pop_growth=&energy_price_pct=
"""
import logging

from django.http import JsonResponse
from django.shortcuts import render

from Energy.calculations import prices
from administrative.admin_units import ADMIN_LEVELS, city_of, neighborhoods_within, resolve_admin_unit
from administrative.calculations.population import get_population, is_extrapolated, population_params
from core.http import problem

logger = logging.getLogger(__name__)

# What-if range of the energy price slider, % change of every tariff component (2022's gas contract price was
# about 2.9x that of 2021 in CBS 85592NED: the range covers a shock of that size on the total bill).
ENERGY_PRICE_PCT_MIN, ENERGY_PRICE_PCT_MAX = -50.0, 150.0


def _cpi():
    """{year: index} of the stored consumer price index (Energy.ConsumerPriceIndex); empty without one."""
    from Energy.models import ConsumerPriceIndex

    return dict(ConsumerPriceIndex.objects.values_list('year', 'index'))


def _water_inputs(unit, neighborhood_ids, year, consumption_override=None):
    """(L per person per day, EUR/m3, consumption year) of the unit: see _water_inputs_source."""
    return _water_inputs_source(unit, neighborhood_ids, year, consumption_override)[:3]


def _water_inputs_source(unit, neighborhood_ids, year, consumption_override=None):
    """(L per person per day, EUR/m3, consumption year, tariff source) of the unit: ConsumptionCapita of its city, and the mean
    MeteredResidential tariff of its neighborhoods weighted by functional meters, inflated with the CPI from its
    tariffYear to `year` (Energy.calculations.prices); without one, the cost of a m3 from the wells
    (watersupply.calculations.extraction.tariff_EUR_m3: labor, energy, chemicals, tax, CO2, drought damage and
    CAPEX); None for what is missing. The source is 'metered', 'wells' (a production cost, not a bill: see
    _retail_water) or None.

    DAG edge: OPEX -> Water_Tariff_Afford (the well-cost fallback)"""
    from Energy.calculations import prices
    from watersupply.calculations.extraction import tariff_EUR_m3
    from watersupply.models import ConsumptionCapita, MeteredResidential

    city = city_of(unit)
    consumption = ConsumptionCapita.for_year(city, year) if city else None
    num = den = 0.0
    priced_year = None
    for tariff, meters, tariff_year in (MeteredResidential.objects.filter(userLocation__neighborhood_id__in=neighborhood_ids)
                                    .values_list('userTariff_EUR_m3', 'functional_meters', 'tariffYear')):
        if tariff is None:
            continue
        w = meters or 1
        num += tariff * w
        den += w
        priced_year = max(priced_year or tariff_year, tariff_year)
    cpi = _cpi()
    metered = prices.project_value(num / den, priced_year, year, cpi) if den else None
    wells = tariff_EUR_m3(year) if metered is None else None   # each well inflates its own costs from its costYear
    # the water panel's consumption slider (core/whatif_state.py) replaces the stored consumption
    return (consumption_override or (consumption.consumption_capita_L_d if consumption else None),
            metered if metered is not None else wells,
            consumption.year if consumption else None,
            'metered' if metered is not None else ('wells' if wells is not None else None))


def _network_inputs(unit, neighborhood_weights, year):
    """(mains km, connections, source) of the unit for the fixed charge: the stored PipeNetwork length inside the unit
    (watersupply.calculations.leakage.mains_km_within) when there is one, else the estimate from the connections
    (chain.mains_km); the connections are the households of its neighborhoods. (None, None, None) without them.

    DAG edge: Network -> OPEX
    """
    from watersupply.calculations import chain, leakage

    connections = sum(h or 0 for h in neighborhood_weights.values())
    if not connections:
        return None, None, None
    try:
        stored = leakage.mains_km_within(unit.geom) if getattr(unit, 'geom', None) else 0.0
    except Exception:
        logger.exception("Population panel: mains length failed")
        stored = 0.0
    return chain.mains_km(stored, connections), connections, 'stored' if stored else 'estimated'


def _retail_water(well_cost, m3, year, cpi, reference_cost=None, mains_km=None, connections=None):
    """
    The yearly water bill of a household from the cost of a m3 from the wells: the published Vitens tariff of the
    nearest listed year, split in the cost layers (chain.retail_tariff_breakdown, distribution a residual calibrated
    to the published tariff), the well cost taken to that year's prices and every amount back to `year` with the CPI.
    `reference_cost` (the baseline well cost of the tariff year) lets a change in the well cost reach the bill (chain.
    retail_tariff_breakdown); `mains_km` and `connections` set the fixed charge by the network length per connection
    (chain.capacity_charge_EUR_yr). None without a published tariff, a well cost or a volume.

    DAG edge: OPEX -> Water_Tariff_Afford
    """
    from Energy.calculations import prices
    from watersupply.calculations import chain

    if well_cost is None or m3 is None:
        return None
    tariff_year = chain.published_tariff_year(year)
    capacity = chain.capacity_charge_EUR_yr(mains_km, connections, tariff_year)
    bill = chain.retail_tariff_breakdown(prices.project_value(well_cost, year, tariff_year, cpi), m3, tariff_year,
                                         reference_cost, capacity)
    if bill is None:
        return None
    out = {k: prices.project_value(v, tariff_year, year, cpi) if k.endswith('_EUR_yr') else v for k, v in bill.items()}
    out['effective_EUR_m3'] = out['total_EUR_yr'] / m3 if m3 else None
    out['tariff_year'] = tariff_year
    out['projected'] = tariff_year != year
    out['passes_through'] = reference_cost is not None
    out['mains_km'] = round(mains_km, 1) if mains_km is not None else None
    out['connections'] = connections
    return out


def _well_reference(year):
    """The baseline cost of a m3 from the wells in the tariff year of `year` (extraction.tariff_EUR_m3): the point at which
    the published tariff holds. None while the wells have no complete costs."""
    from watersupply.calculations import chain
    from watersupply.calculations.extraction import tariff_EUR_m3

    return tariff_EUR_m3(chain.published_tariff_year(year))


def _housing_costs(neighborhood_ids, weights, year, mortgage_rate=None, unit=None):
    """
    Monthly housing cost of a mean household of the unit (housing.calculations.chain.unit_housing_cost): per
    neighborhood the latest HousingAffordability row of `year` or earlier, its rent and mortgage payment
    as derived (rentUsed, mortgageUsed), else the typed medians, and its rental share. None without any.
    `mortgage_rate` (% a year, the housing panel's slider) re-prices the mortgage payment of every neighborhood
    with a house price (chain.median_mortgage, the annuity the stored payment uses); the others keep theirs.
    The rent of a record older than `year` follows the city's rent index (housing rent curve: Pararius asking rent
    carried on with the national series), its house price and mortgage payment the unit's house price index
    (housing curve: WOZ value per m2 carried with the national CBS index): I(year) / I(the record's year). Where
    a curve does not cover the two years the CPI is used.
    The result carries the rate behind the payment (`rate_pct`, the mean of the stored rates without a slider).

    DAG edges: Rent -> Income_Expenses, Mortgage -> Income_Expenses
    """
    from Energy.calculations import prices
    from housing.calculations import chain as housing_chain
    from housing.models import HousingAffordability

    cpi = _cpi()
    hpi, rent_curve = _housing_curves(unit)
    rows, rates = {}, {}
    for aff in (HousingAffordability.objects.filter(neighborhood_id__in=neighborhood_ids, year__lte=year)
                .order_by('neighborhood_id', '-year', '-id').distinct('neighborhood_id')):
        # the record is priced in its own year: later years inflate it with the CPI
        rent = aff.rentUsed if aff.rentUsed is not None else aff.medianRent
        rent = rent * _index_factor(rent_curve, aff.year, year, cpi) if rent is not None else None
        price_factor = _index_factor(hpi, aff.year, year, cpi)
        mortgage = aff.mortgageUsed if aff.mortgageUsed is not None else aff.medianMortgage
        mortgage = mortgage * price_factor if mortgage is not None else None   # the annuity is linear in the price
        rate = aff.mortgageRateUsed
        if mortgage_rate is not None and aff.medianHousePrice:
            mortgage, rate = housing_chain.median_mortgage(aff.medianHousePrice * price_factor, mortgage_rate), mortgage_rate
        rows[aff.neighborhood_id] = (rent, mortgage, aff.rentalShareUsed)
        rates[aff.neighborhood_id] = rate
    cost = housing_chain.unit_housing_cost(rows, weights)
    if cost:
        known = [(r, weights.get(pk) or 1) for pk, r in rates.items() if r is not None]
        cost['rate_pct'] = (sum(r * w for r, w in known) / sum(w for _, w in known)) if known else None
        cost['rate_whatif'] = mortgage_rate is not None
        cost['year'] = max(a for a in HousingAffordability.objects.filter(
            neighborhood_id__in=rows, year__lte=year).values_list('year', flat=True))
    return cost


def _housing_curves(unit):
    """(house price index curve, rent index curve) of the unit from the housing app; None for what is missing."""
    if unit is None:
        return None, None
    from housing.calculations import indicators as housing_indicators

    try:
        hpi = housing_indicators.build_curve(housing_indicators.calculate_price_history(unit))
    except Exception:
        logger.exception("Population panel: house price curve failed")
        hpi = None
    try:
        rent = housing_indicators.calculate_rent_history(unit).get('curve')
    except Exception:
        logger.exception("Population panel: rent curve failed")
        rent = None
    return hpi, rent


def _index_factor(curve, base_year, year, cpi):
    """Price level of `year` over that of `base_year`: from the housing `curve` when it holds both years, else the
    CPI (1.0 without one)."""
    from housing.calculations import chain as housing_chain

    value, base = housing_chain.hpi_at(curve, year)[0], housing_chain.hpi_at(curve, base_year)[0]
    if value and base:
        return value / base
    return prices.inflation_factor(cpi, base_year, year) or 1.0


def _tenure_factors(unit, year, housing):
    """(renters, owners) factors on the area's household income (CBS tenure incomes of the city); None without."""
    from housing.calculations.affordability import tenure_factors

    city = city_of(unit)
    share = housing.get('rental_share') if housing else None
    return tenure_factors(city.pk, year, share) if city else None


def _get_adminUnit_data(level, location, year, pop_scenario, pop_growth, consumption_override=None,
                        mortgage_rate=None, tenure=None):
    """All stored inputs of the panel for one unit; None when the unit is unknown."""
    from administrative.calculations.demographics import unit_profile
    from Energy.calculations import prices
    from Energy.calculations.chain import tariff_dict
    from Energy.models import EnergyTariff
    from housing.calculations.households import income_histories

    unit = resolve_admin_unit(level, location)
    if unit is None:
        return None
    hoods = dict(neighborhoods_within(unit).values_list('pk', 'households'))
    try:
        histories = income_histories(list(hoods))
    except Exception:
        logger.exception("Population panel: income histories failed")
        histories = {}
    consumption_L_d, water_tariff, water_year, water_source = _water_inputs_source(unit, list(hoods), year, consumption_override)
    tariff_history = [tariff_dict(t) for t in EnergyTariff.objects.order_by('year')]
    housing = _housing_costs(list(hoods), hoods, year, mortgage_rate, unit)
    return {
        'adminUnit': unit,
        'population': get_population(unit, year, pop_scenario, pop_growth),
        'population_today': unit.currentPopulation,
        'population_extrapolated': is_extrapolated(unit, year),
        'profile': unit_profile(unit),
        'histories': histories,
        'weights': hoods,
        # the observed tariff of the year, else the nearest one inflated with the CPI to the year
        'tariff': prices.tariff_for_year(tariff_history, year, _cpi()),
        'tariff_history': tariff_history,
        'consumption_L_d': consumption_L_d,
        'consumption_year': water_year,
        'consumption_whatif': bool(consumption_override),
        'housing': housing,
        'tenure_request': tenure,
        'tenure_factors': _tenure_factors(unit, year, housing),
        'water_tariff': water_tariff,
        'water_source': water_source,
        'cpi': _cpi(),
        'water_network': _network_inputs(unit, hoods, year) if water_source == 'wells' else (None, None, None),
        'water_reference': _well_reference(year) if water_source == 'wells' else None,
    }


def _scaled_tariff(tariff, pct):
    """The tariff with every price component changed by `pct` % (the what-if); the tax reduction is kept."""
    if not tariff or not pct:
        return tariff
    factor = 1.0 + pct / 100.0
    return {k: (v * factor if k not in prices.NON_PRICE_FIELDS else v) for k, v in tariff.items()}


def _income_points(histories, weights, year, scale):
    """[{'year', 'income', 'projected'}] of the household income from the first observed year to max(year, last observed)."""
    from housing.calculations import chain as housing_chain

    observed_years = sorted({y for observed, _ in histories.values() for y in observed})
    if not observed_years:
        return []
    last = max(observed_years[-1], year or observed_years[-1])
    points = []
    for y in range(observed_years[0], last + 1):
        income, projected = housing_chain.area_income(histories, weights, y)
        if income is not None:
            points.append({'year': y, 'income': income * scale, 'projected': projected})
    return points


def _build_indicators(data, year, energy_price_pct=0.0):
    """
    Pure: the panel's indicators from the stored inputs and the energy price what-if (% on every tariff component).

    DAG edges: Energy_Cost -> Income_Expenses, Water_Tariff_Afford -> Income_Expenses,
               Rent -> Income_Expenses, Mortgage -> Income_Expenses (dashboard)
    """
    from Energy.calculations import chain as energy_chain
    from housing.calculations import chain as housing_chain
    from watersupply.calculations import chain as water_chain

    from .charts import build_income_chart

    profile = data.get('profile') or {}
    size = profile.get('avgHouseholdSize')
    equivalence = housing_chain.mean_equivalence_scale(profile.get('onePersonHouseholds_pct'), size)

    standardised, projected = housing_chain.area_income(data['histories'], data['weights'], year)
    household_income = standardised * equivalence if standardised and equivalence else None
    points = _income_points(data['histories'], data['weights'], year, equivalence or 1.0)

    tariff = _scaled_tariff(data.get('tariff'), energy_price_pct)
    energy = energy_chain.household_energy_cost(profile.get('gasUse_m3'), profile.get('electricityUse_kWh'), tariff,
                                                profile.get('gasFreeDwellings_pct'))
    energy_history = []
    for t in data.get('tariff_history') or []:
        cost = energy_chain.household_energy_cost(profile.get('gasUse_m3'), profile.get('electricityUse_kWh'), t,
                                                  profile.get('gasFreeDwellings_pct'))
        if cost:
            energy_history.append({'year': t['year'], 'total': round(cost['total'])})
    peak = max((e['total'] for e in energy_history), default=0)
    for e in energy_history:
        e['pct_of_peak'] = round(100.0 * e['total'] / peak, 1) if peak else 0

    water = water_chain.household_water_cost(data.get('consumption_L_d'), size, data.get('water_tariff'))
    water_m3, water_cost = water if water else (None, None)
    # a tariff from the wells is only the production cost: the household pays the whole retail bill
    km, connections, mains_source = data.get('water_network') or (None, None, None)
    retail = (_retail_water(data.get('water_tariff'), water_m3, year, data.get('cpi') or {}, data.get('water_reference'), km, connections)
              if data.get('water_source') == 'wells' else None)
    if retail:
        retail['mains_source'] = mains_source
    if retail:
        water_cost = retail['total_EUR_yr']

    energy_total = energy['total'] if energy else None
    total = (energy_total or 0) + (water_cost or 0) if (energy_total is not None or water_cost is not None) else None
    # All fixed costs per month of a household of one tenure: its rent (renter) or its mortgage payment (owner)
    # + gas, electricity and water (a year / 12). A household pays one of the two, never a blend.
    housing = data.get('housing') or {}
    tenure = housing_chain.choose_tenure(data.get('tenure_request'), housing.get('rent'), housing.get('mortgage'),
                                         housing.get('rental_share'))
    housing_monthly = {housing_chain.TENURE_RENTER: housing.get('rent'),
                       housing_chain.TENURE_OWNER: housing.get('mortgage')}.get(tenure)
    # the tenure's own income (CBS incomes of renters and owners) when known, else the area's household income
    factors = data.get('tenure_factors')
    tenure_income = household_income
    if household_income and factors and tenure:
        tenure_income = household_income * factors[0 if tenure == housing_chain.TENURE_RENTER else 1]
    monthly_total = ((total or 0) / 12 + (housing_monthly or 0)
                     if (total is not None or housing_monthly is not None) else None)
    bars = []
    if monthly_total:
        for key, label, value in (('rent' if tenure == housing_chain.TENURE_RENTER else 'mortgage',
                                   'Rent' if tenure == housing_chain.TENURE_RENTER else 'Mortgage', housing_monthly),
                                  ('gas', 'Gas', energy and energy['gas'] / 12),
                                  ('electricity', 'Electricity', energy and max(energy['electricity'], 0) / 12),
                                  ('water', 'Water', water_cost and water_cost / 12)):
            if value:
                bars.append({'key': key, 'label': label, 'eur': round(value),
                             'pct': round(100.0 * value / monthly_total, 1)})
    all_costs_year = monthly_total * 12 if monthly_total is not None else None

    energy_quote = energy_chain.expense_quote_pct(energy_total, tenure_income if housing_monthly else household_income)
    return {
        'year': year,
        'population': data.get('population'),
        'population_today': data.get('population_today'),
        'population_extrapolated': data.get('population_extrapolated', False),
        'profile': profile or None,
        # income
        'standardised_income': round(standardised) if standardised else None,
        'household_income': round(household_income) if household_income else None,
        'income_projected': projected,
        'equivalence': round(equivalence, 2) if equivalence else None,
        'income_chart': build_income_chart(points, year),
        # expenses
        'energy_price_pct': energy_price_pct,
        'tariff_year': tariff['year'] if tariff else None,
        'tariff_projected': bool(tariff and tariff.get('projected')),
        'tariff_price_year': tariff.get('price_year') if tariff else None,
        'energy': {k: round(v) for k, v in energy.items()} if energy else None,
        'energy_history': energy_history,
        'water_m3': round(water_m3, 1) if water_m3 is not None else None,
        'water_cost': round(water_cost) if water_cost is not None else None,
        'water_tariff': data.get('water_tariff'),
        'water_retail': {k: (round(v) if k.endswith('_EUR_yr') else v) for k, v in retail.items()} if retail else None,
        'consumption_L_d': data.get('consumption_L_d'),
        'consumption_year': data.get('consumption_year'),
        'consumption_whatif': data.get('consumption_whatif', False),
        'expenses_total': round(total) if total is not None else None,
        'monthly_total': round(monthly_total) if monthly_total is not None else None,
        'housing_monthly': round(housing_monthly) if housing_monthly is not None else None,
        'tenure': tenure,
        'tenure_options': [
            {'key': key, 'label': label, 'selected': key == tenure,
             'available': bool(housing.get(field) and housing[field] > 0)}
            for key, label, field in ((housing_chain.TENURE_RENTER, 'Renter', 'rent'),
                                      (housing_chain.TENURE_OWNER, 'Owner', 'mortgage'))],
        'tenure_income': round(tenure_income) if tenure_income and housing_monthly is not None else None,
        'tenure_income_known': bool(household_income and factors and tenure),
        'rent_monthly': round(housing['rent']) if housing.get('rent') is not None else None,
        'mortgage_rate_pct': round(housing['rate_pct'], 2) if housing.get('rate_pct') is not None else None,
        'mortgage_rate_whatif': housing.get('rate_whatif', False),
        'mortgage_monthly': round(housing['mortgage']) if housing.get('mortgage') is not None else None,
        'rental_share_pct': round(housing['rental_share']) if housing.get('rental_share') is not None else None,
        'housing_year': housing.get('year'),
        'housing_quote_pct': (round(energy_chain.expense_quote_pct(housing_monthly * 12, tenure_income), 1)
                              if housing_monthly is not None and tenure_income else None),
        'expense_bars': bars,
        'energy_quote_pct': round(energy_quote, 1) if energy_quote is not None else None,
        'water_quote_pct': (round(energy_chain.expense_quote_pct(water_cost, tenure_income if housing_monthly else household_income), 1)
                            if water_cost is not None and household_income else None),
        'expense_quote_pct': (round(energy_chain.expense_quote_pct(all_costs_year, tenure_income), 1)
                              if all_costs_year is not None and tenure_income else None),
        'energy_poverty_pct': energy_chain.ENERGY_POVERTY_QUOTE_PCT,
        'energy_poor': energy_quote is not None and energy_quote >= energy_chain.ENERGY_POVERTY_QUOTE_PCT,
    }


def _parse_energy_price(params):
    try:
        value = float(params.get('energy_price_pct', 0))
    except (TypeError, ValueError):
        return 0.0
    return min(max(value, ENERGY_PRICE_PCT_MIN), ENERGY_PRICE_PCT_MAX)


def compute_indicators(level, location, year, params):
    """(data, indicators) of one unit and year for the query `params` (population what-if, `energy_price_pct`,
    `consumption` L/person/day of the water what-if); (None, None) for an unknown unit. Writes nothing."""
    pop_scenario, pop_growth = population_params(params)
    try:
        consumption = float(params.get('consumption')) or None
    except (TypeError, ValueError):
        consumption = None
    from housing.calculations import chain as housing_chain

    try:
        rate = float(params.get('mortgage_rate'))
        mortgage_rate = min(max(rate, housing_chain.MORTGAGE_RATE_MIN), housing_chain.MORTGAGE_RATE_MAX)
    except (TypeError, ValueError):
        mortgage_rate = None
    tenure = params.get('tenure')
    data = _get_adminUnit_data(level, location, year, pop_scenario, pop_growth, consumption, mortgage_rate,
                               tenure if tenure in housing_chain.TENURES else None)
    if data is None:
        return None, None
    return data, _build_indicators(data, year, _parse_energy_price(params))


def population_indicators(request, level, location, year):
    from core import whatif_state

    params = whatif_state.params(request)   # the water panel's consumption slider, the energy price
    pop_scenario, pop_growth = population_params(params)
    data, indicators = compute_indicators(level, location, year, params)
    context = {
        'level': level, 'location': location, 'year': year, 'indicators': indicators,
        'pop_scenario': pop_scenario, 'pop_growth': pop_growth,
        'energy_price_min': ENERGY_PRICE_PCT_MIN, 'energy_price_max': ENERGY_PRICE_PCT_MAX,
    }
    if request.headers.get('HX-Request'):
        return render(request, 'mainMap/population/indicators_panel.html', context)
    return render(request, 'mainMap/population/population_indicators.html', context)


def recalculate_indicators(request, level, location, year):
    from core import whatif_state

    _, indicators = compute_indicators(level, location, year, whatif_state.params(request))
    return render(request, 'mainMap/population/indicators_grid.html',
                  {'indicators': indicators, 'year': year, 'level': level, 'location': location})


def population_indicators_json(request, level, location, year):
    """JSON endpoint for programmatic access to the population indicators."""
    data, indicators = compute_indicators(level, location, year, request.GET)
    if data is None:
        return problem(404, 'Administrative unit not found')
    indicators = {k: v for k, v in indicators.items() if k != 'income_chart'}
    name_field = ADMIN_LEVELS.get(level, (None, None))[1]
    return JsonResponse({'adminUnit': getattr(data['adminUnit'], name_field, location), 'year': year,
                         'indicators': indicators})
