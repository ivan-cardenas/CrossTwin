"""
Database inputs of the affordability stress (HousingAffordability.save(), the dashboard's rate slider).

The equations live in housing/calculations/chain.py; the readers here fetch what they need from the stored
rows: the rental share of the other neighborhoods, the WOZ value of the median home and the DNB mortgage rate
of the year. No receivers and no writes.
"""
SHARE_FROM_PROFILE = "neighborhood's social profile (KEA)"
SHARE_FROM_OTHERS = "mean of the other neighborhoods' social profiles"
PRICE_FROM_WOZ = "CBS mean WOZ value"
PRICE_FROM_INPUT = "stored median house price (input)"
RATE_SOURCE = "DNB new-business rate, yearly mean"


def rental_share(neighborhood_id, profile):
    """
    (rental share %, source) of a neighborhood: its own social profile's, else the mean of the other neighborhoods'
    profiles (never an assumed 50/50); (None, None) when no profile has one.

    DAG edge: Social_Profile -> Affordability_Stress
    """
    from housing import models
    from housing.calculations import chain

    if profile is not None and profile.rentalHousing_pct is not None:
        return profile.rentalHousing_pct, SHARE_FROM_PROFILE
    others = (models.NeighborhoodSocialProfile.objects.exclude(neighborhood_id=neighborhood_id)
              .filter(rentalHousing_pct__isnull=False).values_list("rentalHousing_pct", flat=True))
    share = chain.mean_rental_share(others)
    return (share, SHARE_FROM_OTHERS) if share is not None else (None, None)


def woz_price(neighborhood_id, year):
    """(mean WOZ value in EUR, WOZ year) of the neighborhood: that of `year`, else the closest earlier, else the earliest later; (None, None) without one."""
    from housing.models import WOZValue

    rows = WOZValue.objects.filter(neighborhood_id=neighborhood_id, avgWOZ_EUR__isnull=False)
    row = rows.filter(year__lte=year).order_by("-year").first() or rows.order_by("year").first()
    return (row.avgWOZ_EUR, row.year) if row else (None, None)


def yearly_mortgage_rates():
    """{year: mean % of the headline DNB series (chain.MORTGAGE_HEADLINE)} of the stored monthly rates."""
    from django.db.models import Avg

    from housing.calculations import chain
    from housing.models import MortgageRate

    yearly = MortgageRate.objects.filter(**chain.MORTGAGE_HEADLINE).values("year").annotate(mean=Avg("ratePct"))
    return {r["year"]: round(r["mean"], 2) for r in yearly}


def mortgage_rate(year):
    """(rate %, year it belongs to) the median mortgage of `year` uses; (None, None) without a stored DNB rate."""
    from housing.calculations import chain

    return chain.mortgage_rate_at(yearly_mortgage_rates(), year)


def tenure_factors(city_id, year, rental_share_pct):
    """(renters, owners) factors on the median income of a neighborhood of `city_id` (chain.tenure_income_factors); None without CBS tenure incomes."""
    from housing.calculations import chain
    from housing.models import TenureIncome

    tenure = TenureIncome.for_year(city_id, year) if city_id else None
    if tenure is None:
        return None
    return chain.tenure_income_factors(tenure.renterIncome_EUR, tenure.ownerIncome_EUR, tenure.allIncome_EUR,
                                       rental_share_pct)


def water_bill(neighborhood_id, year):
    """
    (EUR a year, source) of the mean household's water in `year`: the city's consumption x the neighborhood's mean
    household size x the metered tariff of the neighborhood (weighted by functional meters, CPI-inflated to `year`),
    else the published Vitens tariff. (None, None) without a consumption record or household size.

    DAG edge: Water_Tariff_Afford -> Income_Expenses
    """
    from administrative.models import Neighborhood
    from Energy.calculations import prices
    from watersupply.calculations import chain as water_chain
    from watersupply.calculations.collection import cpi_by_year
    from watersupply.models import ConsumptionCapita, MeteredResidential

    hood = Neighborhood.objects.filter(pk=neighborhood_id).values("avgHouseholdSize", "district__city_id").first()
    if not hood or not hood["avgHouseholdSize"] or hood["district__city_id"] is None:
        return None, None
    record = ConsumptionCapita.for_year(hood["district__city_id"], year)
    litres = record.consumption_capita_L_d if record else None
    if litres is None:
        return None, None
    cpi = cpi_by_year()
    rows = MeteredResidential.objects.filter(userLocation__neighborhood_id=neighborhood_id,
                                             userTariff_EUR_m3__isnull=False)
    num = den = 0.0
    for tariff, meters, tariff_year in rows.values_list("userTariff_EUR_m3", "functional_meters", "tariffYear"):
        weight = meters or 1
        num += prices.project_value(tariff, tariff_year, year, cpi) * weight
        den += weight
    if den:
        cost = water_chain.household_water_cost(litres, hood["avgHouseholdSize"], num / den)
        return cost[1], "metered tariff"
    tariff_year = water_chain.published_tariff_year(year)
    m3 = litres * hood["avgHouseholdSize"] * water_chain.DAYS_PER_YEAR / 1000.0
    bill = water_chain.published_bill_EUR_yr(m3, 1, tariff_year)[0]
    return prices.project_value(bill, tariff_year, year, cpi), f"published Vitens tariff {tariff_year}"


def energy_bill(neighborhood_id, year):
    """
    (EUR a year, source) of the mean dwelling's gas and electricity in `year`: its CBS use per dwelling x the
    consumer tariffs of the year (the nearest observed one, CPI-inflated). (None, None) without use or tariffs.

    DAG edge: Energy_Cost -> Income_Expenses
    """
    from administrative.models import Neighborhood
    from Energy.calculations import chain as energy_chain
    from Energy.calculations import prices
    from Energy.models import EnergyTariff
    from watersupply.calculations.collection import cpi_by_year

    use = (Neighborhood.objects.filter(pk=neighborhood_id)
           .values("gasUse_m3", "electricityUse_kWh", "gasFreeDwellings_pct").first())
    if not use:
        return None, None
    history = [energy_chain.tariff_dict(t) for t in EnergyTariff.objects.order_by("year")]
    tariff = prices.tariff_for_year(history, year, cpi_by_year())
    cost = energy_chain.household_energy_cost(use["gasUse_m3"], use["electricityUse_kWh"], tariff,
                                              use["gasFreeDwellings_pct"])
    return (cost["total"], f"CBS 85592NED tariffs {tariff['year']}") if cost else (None, None)
