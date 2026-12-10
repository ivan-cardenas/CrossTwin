"""
Collection of the water bill: which share of the metered households can afford the tariff.

The test is the one of the Population panel (mainMap/views_population.py::_build_indicators, `water_quote_pct`): the
yearly water bill of the mean household of the neighborhood (consumption x household size x tariff,
chain.household_water_cost) against its household income (CBS standardised income x the household's equivalence
scale, housing chain.area_income / mean_equivalence_scale).

DAG edge: Water_Tariff_Afford -> CollectionRatio
"""


def household_income_EUR_yr(neighborhood_id, year):
    """
    (household income EUR/yr, mean household size) of the neighborhood in `year`: the standardised income
    (housing households.income_histories, projected with its trend beyond the last observed year) times the
    equivalence scale of its households. (None, size) without income or household figures.
    """
    from administrative.models import Neighborhood
    from housing.calculations import chain as housing_chain
    from housing.calculations.households import income_histories

    row = (Neighborhood.objects.filter(pk=neighborhood_id)
           .values('avgHouseholdSize', 'onePersonHouseholds_pct', 'households', 'currentPopulation').first())
    if not row:
        return None, None
    size = row['avgHouseholdSize']
    if not size and row['currentPopulation'] and row['households']:
        size = row['currentPopulation'] / row['households']
    equivalence = housing_chain.mean_equivalence_scale(row['onePersonHouseholds_pct'], size)
    standardised, _ = housing_chain.area_income(income_histories([neighborhood_id]), {}, year)
    income = standardised * equivalence if standardised and equivalence else None
    return income, size


def cpi_by_year():
    """{year: index} of the consumer price index (Energy.ConsumerPriceIndex) that inflates a tariff."""
    from Energy.models import ConsumerPriceIndex

    return dict(ConsumerPriceIndex.objects.values_list('year', 'index'))


def affordability_of(neighborhood_id, tariff_EUR_m3, tariff_year, consumption_L_d, threshold_pct, year=None, cpi=None):
    """
    (burden %, affordable share) of a metered row in `year` (default: its tariff year): the household water bill as
    % of the household income, the same quotient the Population panel shows, and the share of the bills within the
    threshold (chain.affordable_share). The tariff is priced in `tariff_year` and inflated to `year` with the CPI
    (Energy.calculations.prices.project_value); the income is that of `year` (observed, else the neighborhood's
    trend). Both move with the year, so the share does. (None, None) while an input is missing, so the stored
    collection stays unchanged.

    DAG edge: Water_Tariff_Afford -> CollectionRatio
    """
    from Energy.calculations import prices

    from . import chain

    if consumption_L_d is None or tariff_EUR_m3 is None:
        return None, None
    year = tariff_year if year is None else year
    if year != tariff_year:
        tariff_EUR_m3 = prices.project_value(tariff_EUR_m3, tariff_year, year, cpi if cpi is not None else cpi_by_year())
    income, size = household_income_EUR_yr(neighborhood_id, year)
    cost = chain.household_water_cost(consumption_L_d, size, tariff_EUR_m3)
    burden = chain.water_burden_pct(cost[1], income) if cost else None
    if burden is None:
        return None, None
    return burden, chain.affordable_share(burden, threshold_pct)


def meter_collection_ratio(meter, year, cpi):
    """
    Collected / installed meters of a MeteredResidential row in `year`, 0..1, scaled by the share that can afford
    the tariff of that year (the consumption of the city's record of the year). The stored `affordable_share` is
    used for the row's own tariff year.

    DAG edges: Metered_Res_Water -> CollectionRatio, Water_Tariff_Afford -> CollectionRatio
    """
    from watersupply.models import ConsumptionCapita

    from . import chain

    share = meter.affordable_share
    if year != meter.tariffYear:
        hood = meter.userLocation.neighborhood
        record = ConsumptionCapita.for_year(hood.district.city if hood.district else None, year)
        _, share = affordability_of(hood.pk, meter.userTariff_EUR_m3, meter.tariffYear,
                                    record.consumption_capita_L_d if record else None,
                                    meter.userAffordability_PCT, year, cpi)
    return chain.effective_collection_ratio(meter.collected_meters, meter.installed_meters, share)


def meter_revenue_EUR(meter, year, cpi):
    """
    Yearly revenue of a MeteredResidential row in `year` (chain.metered_revenue_EUR_yr): the city's consumption of
    that year, the tariff inflated with the CPI from its tariff year, and the collection ratio of that year
    (meter_collection_ratio). Without a consumption record or people served the stored Recovery_EUR stays.

    DAG edges: Water_Tariff_Afford -> CollectionRatio, CollectionRatio -> OPEX_Recovery
    """
    from Energy.calculations import prices
    from watersupply.models import ConsumptionCapita

    from . import chain

    hood = meter.userLocation.neighborhood
    record = ConsumptionCapita.for_year(hood.district.city if hood.district else None, year)
    revenue = chain.metered_revenue_EUR_yr(
        record.consumption_capita_L_d if record else None, meter.userLocation.populationServed,
        prices.project_value(meter.userTariff_EUR_m3, meter.tariffYear, year, cpi),
        meter_collection_ratio(meter, year, cpi))
    return meter.Recovery_EUR if revenue is None else revenue


def assumed_meters(neighborhoods, year=None):
    """
    Stand-in meters of the users locations of `neighborhoods` that have no MeteredResidential row, for display only
    (nothing is stored). ASSUMPTIONS: one meter per home within reach of a pipe, all of them functional, and the
    collected ones are those of homes that can afford the published Vitens tariff of `year` (CPI-projected; mean
    household of the neighborhood, threshold chain.WATER_AFFORDABILITY_THRESHOLD_PCT; all of them without an income
    or consumption figure). Revenue is excl. VAT and Tap Water Tax.

    Returns {'installed', 'functional', 'collected', 'revenue_EUR'} (meter counts; revenue 0 without consumption).

    DAG edges: NumberUsers -> Metered_Res_Water, Water_Tariff_Afford -> CollectionRatio,
               CollectionRatio -> OPEX_Recovery
    """
    from Energy.calculations import prices
    from watersupply.models import ConsumptionCapita, MeteredResidential, UsersLocation

    from . import chain
    from .users import neighborhood_users

    year = year or max(chain.PUBLISHED_WATER_TARIFF)
    tariff_year = chain.published_tariff_year(year)
    locations = list(
        UsersLocation.objects.filter(neighborhood__in=neighborhoods, buffer_m__isnull=False)
        .exclude(pk__in=MeteredResidential.objects.values('userLocation_id'))
        .select_related('neighborhood__district__city'))
    by_buffer = {}
    for location in locations:
        by_buffer.setdefault(location.buffer_m, []).append(location.neighborhood_id)
    homes = {}
    for buffer_m, ids in by_buffer.items():
        homes.update(neighborhood_users(ids, buffer_m))

    out = {'installed': 0, 'functional': 0, 'collected': 0.0, 'revenue_EUR': 0.0}
    cpi = cpi_by_year() if locations else {}
    records = {}
    for location in locations:
        found = homes.get(location.neighborhood_id)
        installed = found.dwellings_served if found else 0
        if not installed:
            continue
        hood = location.neighborhood
        city = hood.district.city if hood.district else None
        if city not in records:
            records[city] = ConsumptionCapita.for_year(city, year) if city else None
        litres = records[city].consumption_capita_L_d if records[city] else None

        share = None
        income, size = household_income_EUR_yr(hood.pk, year)
        if litres is not None and size and income:
            bill = chain.published_bill_EUR_yr(litres * size * chain.DAYS_PER_YEAR / 1000.0, 1, tariff_year)[0]
            share = chain.affordable_share(chain.water_burden_pct(
                prices.project_value(bill, tariff_year, year, cpi), income))
        collected = installed * chain.effective_collection_ratio(installed, installed, share)

        out['installed'] += installed
        out['functional'] += installed
        out['collected'] += collected
        if litres is not None and location.populationServed:
            m3 = litres * location.populationServed * chain.DAYS_PER_YEAR / 1000.0
            kept = chain.published_bill_EUR_yr(m3, installed, tariff_year)[1]
            out['revenue_EUR'] += prices.project_value(kept, tariff_year, year, cpi) * collected / installed
    return out
