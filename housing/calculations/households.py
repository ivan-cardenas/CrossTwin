"""
Households of the dwellings and the inputs of their affordability stress (database side; the equations are in
housing/calculations/chain.py: draw_households, income_trend, household_distribution).

`assign_households` gives each dwelling (a Property with the BAG residential function) a household: one adult alone, or a
couple with children, a seeded draw from the neighborhood's CBS share of one-person households (the children so that the
multi-person households have the size implied by the neighborhood's CBS mean household size, else the municipality's), and an income class (the
national low 40 % / middle 40 % / top 20 %, a seeded draw from the neighborhood's CBS shares) that spreads the incomes
around the neighborhood's mean (housing.Household). The
stress itself is not stored: it follows from the household, its tenure (a Rentals row = rented), its dwelling's rent or
modelled price and the income of the scenario year, so the dashboard computes it for any year and mortgage rate.

DAG edge: Household_Size -> Property (composition; assignment run by staff from the housing dashboard, no receiver)
"""
import logging
from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from . import chain

logger = logging.getLogger(__name__)

DWELLING = "Residential function"   # BAG woonfunctie label in Property.usageFunction
CHUNK = 5000


def _city_household_figures(city_ids):
    """{city id: (one-person share of the households in %, mean size of the multi-person ones)} of the newest CBS year with both."""
    from housing.models import HouseholdSize

    figures = {}
    for row in (HouseholdSize.objects.filter(city_id__in=city_ids, households__gt=0, onePersonHouseholds__isnull=False)
                .order_by("city_id", "-year")):
        if row.city_id in figures:
            continue
        figures[row.city_id] = (100.0 * row.onePersonHouseholds / row.households,
                                chain.multi_person_size(row.population, row.households, row.onePersonHouseholds))
    return figures


def latest_class_shares(neighborhood_ids):
    """{neighborhood id: chain.class_shares} from the newest affordability record that has both CBS income-class shares."""
    from housing.models import HousingAffordability

    shares = {}
    for hood, low, high in (HousingAffordability.objects
                            .filter(neighborhood_id__in=list(neighborhood_ids), lowIncomeShare_pct__isnull=False,
                                    highIncomeShare_pct__isnull=False)
                            .order_by("year").values_list("neighborhood_id", "lowIncomeShare_pct", "highIncomeShare_pct")):
        shares[hood] = chain.class_shares(low, high)
    return shares


def assign_households(city_id=None, seed=chain.HOUSEHOLD_SEED):
    """
    Draw the household of every dwelling and store it as housing.Household; `city_id` limits the run to one municipality.

    A neighborhood without its own CBS share of one-person households uses its municipality's share and multi-person size;
    one with its share and mean household size (Wijken en Buurten) draws its children from its own multi-person size
    (chain.multi_person_size_from_mean). Returns {"dwellings",
    "households", "alone", "couples", "children", "classed", "no_share", "seed"}: dwellings considered, rows written,
    one-person and multi-person households, the children drawn, households given an income class (their neighborhood
    has the CBS income shares: import CBS_Income_<year> first), dwellings whose neighborhood and municipality have no share
    (no household) and the seed.
    """
    from administrative.models import Neighborhood
    from builtup.models import Property

    from housing.models import Household

    dwellings = Property.objects.filter(usageFunction__contains=[DWELLING], building__neighborhood__isnull=False)
    if city_id is not None:
        dwellings = dwellings.filter(building__neighborhood__district__city_id=city_id)
    rows = list(dwellings.values_list("pk", "building__neighborhood_id", "building__neighborhood__district__city_id"))
    by_hood, city_of = defaultdict(list), {}
    for pk, hood, city in rows:
        by_hood[hood].append(pk)
        city_of[hood] = city
    own = {pk: (share, size) for pk, share, size in
           Neighborhood.objects.filter(pk__in=by_hood, onePersonHouseholds_pct__isnull=False)
           .values_list("pk", "onePersonHouseholds_pct", "avgHouseholdSize")}
    city_figures = _city_household_figures({c for c in city_of.values() if c})
    class_shares = latest_class_shares(by_hood)

    now = timezone.now()
    new, alone, couples, children, classed, no_share = [], 0, 0, 0, 0, 0
    for hood, pks in by_hood.items():
        city_share, city_multi = city_figures.get(city_of[hood], (None, None))
        share, size = own.get(hood, (city_share, None))
        hood_multi = chain.multi_person_size_from_mean(size, share) if hood in own else None
        multi_size = hood_multi or city_multi
        drawn = chain.draw_households(pks, share, multi_size, seed, hood)
        if drawn is None:
            no_share += len(pks)
            continue
        method = (f"{chain.HOUSEHOLD_METHOD}; alone {share:.1f} % ({'buurt' if hood in own else 'municipality'}), "
                  f"multi-person size {'-' if multi_size is None else round(multi_size, 2)} "
                  f"({'buurt' if hood_multi else 'municipality'}); seed {seed}")[:255]
        classes = chain.draw_income_classes(pks, class_shares.get(hood), seed, hood)
        if classes:
            method = f"{method[:200]}; income class from the CBS low-40 %/top-20 % shares"[:255]
        for pk, (adults, kids) in drawn.items():
            new.append(Household(dwelling_id=pk, adults=adults, children=kids, incomeClass=classes.get(pk, ""), seed=seed,
                                 method=method, last_updated=now))
            classed += pk in classes
            alone += adults == 1
            couples += adults > 1
            children += kids
    pks = [h.dwelling_id for h in new]
    with transaction.atomic():
        for start in range(0, len(pks), CHUNK):
            Household.objects.filter(dwelling_id__in=pks[start:start + CHUNK]).delete()
        Household.objects.bulk_create(new, batch_size=CHUNK)
    return {"dwellings": len(rows), "households": len(new), "alone": alone, "couples": couples,
            "children": children, "classed": classed, "no_share": no_share, "seed": seed}


def income_histories(neighborhood_ids):
    """
    {neighborhood id: (observed {year: income}, trend)} of the imported household income of each neighborhood
    (HousingAffordability rows with an `incomeSource`: the CBS standardised income), with the income_trend of each shrunk
    toward the median own trend of the neighborhoods of its municipality.
    """
    from administrative.models import Neighborhood

    from housing.models import HousingAffordability

    city_of = dict(Neighborhood.objects.filter(pk__in=list(neighborhood_ids)).values_list("pk", "district__city_id"))
    cities = {c for c in city_of.values() if c}
    siblings = dict(Neighborhood.objects.filter(district__city_id__in=cities).values_list("pk", "district__city_id"))
    series = defaultdict(dict)
    for hood, year, income in (HousingAffordability.objects.filter(neighborhood_id__in=list(siblings))
                               .exclude(incomeSource="").values_list("neighborhood_id", "year", "medianIncome")):
        series[hood][year] = income
    own = {hood: chain.income_growth(sorted(values.items()))[0] for hood, values in series.items()}
    prior = {}
    for city in cities:
        growths = sorted(g for hood, g in own.items() if g is not None and siblings.get(hood) == city)
        prior[city] = chain.median(growths)
    return {hood: (series[hood], chain.income_trend(sorted(series[hood].items()), prior.get(city_of.get(hood))))
            for hood in neighborhood_ids if series.get(hood)}


def household_inputs(neighborhood_ids):
    """
    (households, areas) for chain.household_distribution of the dwellings of `neighborhood_ids`: one dict per
    housing.Household (its adults and children, whether it is rented, the monthly rent of its Rentals row, the price of
    its dwelling = modelled price per m2 x area, else the neighborhood's WOZ-based median house price) and one per neighborhood
    (observed income and trend, SES score, the tenure income factors at the neighborhood's own share of rented dwellings, the
    income-class factors from its CBS shares and the national class means).
    Neighborhoods without an imported income are left out. Read-only.
    """
    from administrative.models import Neighborhood

    from housing.models import Household, HousingAffordability, IncomeClassMean, NeighborhoodSocialProfile, Rentals
    from . import affordability

    ids = list(neighborhood_ids)
    histories = income_histories(ids)
    rows = list(Household.objects.filter(dwelling__building__neighborhood_id__in=list(histories))
                .values_list("dwelling_id", "adults", "children", "incomeClass", "dwelling__building__neighborhood_id",
                             "dwelling__modelledPrice_EUR_per_sqm", "dwelling__livingArea", "dwelling__grossArea"))
    rents = {}
    pks = [r[0] for r in rows]
    for start in range(0, len(pks), CHUNK):
        rents.update(Rentals.objects.filter(property_id__in=pks[start:start + CHUNK]).values_list("property_id", "monthlyRent"))
    latest_price = {}
    for hood, price in (HousingAffordability.objects.filter(neighborhood_id__in=list(histories), medianHousePrice__isnull=False)
                        .order_by("year").values_list("neighborhood_id", "medianHousePrice")):
        latest_price[hood] = price
    ses = dict(NeighborhoodSocialProfile.objects.filter(neighborhood_id__in=list(histories))
               .values_list("neighborhood_id", "socioEconomicStatus"))
    city_of = dict(Neighborhood.objects.filter(pk__in=list(histories)).values_list("pk", "district__city_id"))

    households, rented_count, total = [], defaultdict(int), defaultdict(int)
    for pk, adults, children, income_class, hood, per_sqm, living, gross in rows:
        rented = pk in rents
        area_sqm = living or gross
        price = per_sqm * area_sqm if per_sqm and area_sqm else latest_price.get(hood)
        households.append({"area": hood, "adults": adults, "children": children, "income_class": income_class, "rented": rented,
                           "rent": rents.get(pk), "price": price})
        total[hood] += 1
        rented_count[hood] += rented
    means = chain.class_means(IncomeClassMean.latest_means()[0])
    shares = latest_class_shares(histories)
    areas = {}
    for hood, (observed, trend) in histories.items():
        share = 100.0 * rented_count[hood] / total[hood] if total[hood] else None
        factors = affordability.tenure_factors(city_of.get(hood), 9999, share)
        areas[hood] = {"observed": observed, "trend": trend, "ses": ses.get(hood),
                       "renter_factor": factors[0] if factors else None, "owner_factor": factors[1] if factors else None,
                       "class_factors": chain.class_factors(shares.get(hood), means)}
    return households, areas
