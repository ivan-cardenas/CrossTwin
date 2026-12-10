"""
The population -> household size -> housing demand / residents chain of the
housing module, written once and used by both paths:

* the stored path: HouseholdSize / HousingSupplyDemand save() and
  housing/signals.py (Property.residents) with the *baseline* population of the
  record's year (CBS median forecast, no extra growth);
* the dashboard path: views._build_indicators with the request's what-ifs
  (population dock + the "persons per home" slider), never written.

Everything here is pure; the dashboard with default controls equals the stored
values because both call these functions.

    average_size  = population / households          (CBS, per city and year)
    demand_units  = population / average_size         (homes needed)
    residents     = the neighborhood's CBS mean household size, else the
                    city's average_size              (per occupied dwelling)

DAG edges: Total_Population, Household_Size -> Housing_Demand
           Household_Size -> Property
"""

from builtup.calculations.regulations import MIN_VERBLIJFSGEBIED_M2

# Slider range of the dashboard's "persons per home" control; also the plausible
# range stored values are checked against (NL average is ~2.1, 1-person-heavy
# student cities fall below 1.8).
SIZE_MIN = 1.0
SIZE_MAX = 4.0

# Range of the "residents living alone" slider, % of the residents. Neighborhood
# values (CBS one-person households x households / inhabitants) reach about 60 %
# in student and city-centre areas.
ALONE_MIN = 0.0
ALONE_MAX = 70.0

# A dwelling counts as a usable home from this floor area (m2). The Bbl needs at
# least 18 m2 verblijfsgebied per dwelling (IPLO infoblad, core/data_sources.py
# "Bbl"); the BAG usable area (oppervlakte) is at least the verblijfsgebied, so a
# unit below 18 m2 certainly is not a home. Rooms, studios in care or student
# complexes and similar fall out; a unit above it is kept even if it is not
# (a lower bound on what is excluded).
MIN_DWELLING_AREA_SQM = MIN_VERBLIJFSGEBIED_M2

# ── Affordability stress ─────────────────────────────────────────────
#
#   cost    = tenure-weighted monthly housing cost (rent / mortgage)
#   burden  = 12 x cost / annual median income
#   adjusted = burden x (1 + SES_WEIGHT x clamp(-SES, -SES_CLAMP, SES_CLAMP))
#   level   = low (< 30 %), moderate (30-40 %), high (>= 40 %) of `adjusted`
#
# A neighborhood with a below-average socio-economic status (negative CBS score)
# has less reserve to absorb the same housing cost, so its burden counts for more.

# Housing-cost burden bands, share of income. 40 % is the Eurostat "housing cost
# overburden" threshold (EU-SILC, share of disposable income); 30 % is the common
# affordability rule of thumb (Nibud / OECD). Both are applied to the record's
# `medianIncome`; the CBS import fills it with the mean standardised DISPOSABLE
# household income (HousingAffordability.incomeSource), typed values are gross.
BURDEN_MODERATE = 0.30
BURDEN_HIGH = 0.40

# SES modifier: +/- 10 % of the burden per standard deviation of the CBS status
# score, clamped at +/- 2 SD. A modelling assumption (no published coefficient):
# a calibration parameter to test in a sensitivity run, not a measured value.
SES_WEIGHT = 0.10
SES_CLAMP = 2.0

STRESS_METHOD = "cost-burden incl. water and energy, household income, 30/40 % x SES 10 %/SD (v3)"   # stored with every derived row


def monthly_housing_cost(rent, mortgage, rental_share_pct=None):
    """
    Monthly housing cost of a neighborhood in EUR; None without a usable input.

    Both rent and mortgage given: weighted by the share of rental dwellings
    (`rental_share_pct`, 0-100), the plain mean when that share is unknown. Only
    one given: that one. Values <= 0 count as missing.
    """
    rent = rent if rent and rent > 0 else None
    mortgage = mortgage if mortgage and mortgage > 0 else None
    if rent is None or mortgage is None:
        return rent if mortgage is None else mortgage
    share = 0.5 if rental_share_pct is None else min(max(rental_share_pct, 0.0), 100.0) / 100.0
    return share * rent + (1.0 - share) * mortgage


def monthly_utilities(water_EUR_yr, energy_EUR_yr):
    """
    Water and energy bills of a mean household per month, EUR (Eurostat counts them as housing cost in its 40 %
    overburden rate). One missing bill leaves the other; None without both.

    DAG edges: Water_Tariff_Afford -> Income_Expenses, Energy_Cost -> Income_Expenses
    """
    bills = [b for b in (water_EUR_yr, energy_EUR_yr) if b is not None]
    return sum(bills) / 12.0 if bills else None


TENURE_RENTER, TENURE_OWNER = 'renter', 'owner'
TENURES = (TENURE_RENTER, TENURE_OWNER)


def choose_tenure(requested, rent, mortgage, rental_share_pct=None):
    """
    The tenure whose housing cost a household card shows: `requested` when it is a tenure with a cost
    (renter: rent, owner: mortgage payment), else the majority tenure of the area (rented when the share of
    rental dwellings is 50 % or more), else the one that has a cost. None without any cost.
    A household pays rent or a mortgage, never a blend of the two.
    """
    available = {TENURE_RENTER: bool(rent and rent > 0), TENURE_OWNER: bool(mortgage and mortgage > 0)}
    if requested in TENURES and available[requested]:
        return requested
    if rental_share_pct is not None:
        majority = TENURE_RENTER if rental_share_pct >= 50 else TENURE_OWNER
        if available[majority]:
            return majority
    return next((t for t in TENURES if available[t]), None)


def unit_housing_cost(rows, weights):
    """
    Monthly housing cost of a mean household in an area, from its neighborhoods' derived rent, mortgage
    payment and share of rental dwellings: {neighborhood: (rent, mortgage, rental_share_pct)} and
    {neighborhood: households} (the weight; 1 where missing). Each neighborhood's cost is
    monthly_housing_cost (tenure-weighted rent and mortgage); the area's is their household-weighted mean.
    Returns {'monthly', 'rent', 'mortgage', 'rental_share'} (EUR per month, %; each None where no neighborhood
    has it), or None without any housing cost. 'monthly' is an area average over tenures; a household card
    shows the rent (renter) or the mortgage payment (owner), see choose_tenure.

    DAG edges: Rent -> Income_Expenses, Mortgage -> Income_Expenses (dashboard)
    """
    def mean(values):
        values = [(v, w) for v, w in values if v is not None]
        total = sum(w for _, w in values)
        return sum(v * w for v, w in values) / total if total else None

    monthly, rent, mortgage, share = [], [], [], []
    for pk, (r, m, s) in rows.items():
        weight = weights.get(pk) or 1
        cost = monthly_housing_cost(r, m, s)
        monthly.append((cost, weight))
        rent.append((r if r and r > 0 else None, weight))
        mortgage.append((m if m and m > 0 else None, weight))
        share.append((s, weight))
    result = {'monthly': mean(monthly), 'rent': mean(rent), 'mortgage': mean(mortgage), 'rental_share': mean(share)}
    return result if result['monthly'] is not None else None


# A neighborhood's median rent is taken from its stored rentals only from this many: a median of a handful of
# generated rents says little about the neighborhood. An assumption (no published value): below it the stored
# input is used. A calibration parameter to test in a sensitivity run, not a measured value.
MIN_RENTALS_FOR_MEDIAN = 30
RENT_FROM_RENTALS = "median of the neighborhood's stored rentals"
RENT_FROM_INPUT = "stored median rent (input)"


def median(values):
    """Median of a list of numbers; None for an empty list."""
    ordered = sorted(values)
    if not ordered:
        return None
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


def affordability_rent(rental_rents, stored_rent, minimum=MIN_RENTALS_FOR_MEDIAN):
    """
    (monthly rent per household, source) the affordability burden uses: the median of the neighborhood's stored
    rentals (rent of a dwelling = what its household pays) when there are at least `minimum`, else the typed
    median rent, else (None, None). The rent is per household like the median income it is compared with.

    DAG edge: Rent -> Income_Expenses
    """
    rents = [r for r in rental_rents if r is not None and r > 0]
    if len(rents) >= minimum:
        return median(rents), RENT_FROM_RENTALS
    if stored_rent and stored_rent > 0:
        return stored_rent, RENT_FROM_INPUT
    return None, None


def implied_income(net_cost, woonquote_pct):
    """
    Annual disposable household income of a group, EUR, implied by CBS: the mean net housing cost (netto
    woonlasten, per month) over the mean woonquote (net housing cost as % of the disposable income). A ratio of
    two means, so only an approximation of the mean income (CBS's woonquote is a mean of household ratios); it is
    used as a relative size between tenures, not as an income level. None without both.
    """
    if not net_cost or not woonquote_pct or net_cost <= 0 or woonquote_pct <= 0:
        return None
    return 12.0 * net_cost / (woonquote_pct / 100.0)


def tenure_income_factors(renter_income, owner_income, all_income, renter_share_pct=None):
    """
    (renters, owners) factors on a neighborhood's median household income: the implied income of the tenure over
    that of all households of the municipality, rescaled so that the household-weighted mean of the two factors is
    1 at the neighborhood's rental share (the split redistributes the median income, it does not change it).
    None without the three incomes. An unknown share counts as 50 %, like monthly_housing_cost.
    """
    if not renter_income or not owner_income or not all_income or all_income <= 0:
        return None
    share = 0.5 if renter_share_pct is None else min(max(renter_share_pct, 0.0), 100.0) / 100.0
    renters, owners = renter_income / all_income, owner_income / all_income
    scale = share * renters + (1.0 - share) * owners
    return renters / scale, owners / scale


def tenure_burdens(rent, mortgage, median_income, renter_share_pct, factors):
    """
    (renter burden, owner burden, combined burden), shares of the income (0.3 = 30 %): the rent over the renters'
    income and the mortgage payment over the owners' income, the incomes being the median household income times the
    tenure factors (tenure_income_factors); the combined burden is the mean of the two weighted by the rental share.
    Any part without its input is None; the caller keeps the blended burden (housing_cost_burden) when the
    combined one is None.

    DAG edge: Rent -> Income_Expenses
    """
    if not factors or not median_income or median_income <= 0:
        return None, None, None
    share = 0.5 if renter_share_pct is None else min(max(renter_share_pct, 0.0), 100.0) / 100.0
    renter = housing_cost_burden(rent, median_income * factors[0])
    owner = housing_cost_burden(mortgage, median_income * factors[1])
    combined = share * renter + (1.0 - share) * owner if renter is not None and owner is not None else None
    return renter, owner, combined


TENURE_BURDEN_METHOD = "rent / renters' income, mortgage / owners' income (CBS 85950NED woonquote ratios), weighted by rental share (v1)"


def housing_cost_burden(monthly_cost, annual_income):
    """Share of the annual income spent on housing (None without both inputs)."""
    if not monthly_cost or not annual_income or annual_income <= 0:
        return None
    return 12.0 * monthly_cost / annual_income


def ses_modifier(socio_economic_status):
    """
    Factor on the cost burden for the neighborhood's CBS socio-economic status
    score (standardised, negative = below average). 1.0 without a score.

    DAG edge: Social_Profile -> Affordability_Stress
    """
    if socio_economic_status is None:
        return 1.0
    return 1.0 + SES_WEIGHT * max(-SES_CLAMP, min(SES_CLAMP, -socio_economic_status))


def affordability_stress_level(burden, socio_economic_status=None):
    """
    'low' | 'moderate' | 'high' for a housing-cost burden, after the SES modifier;
    None without a burden (the caller keeps the stored level).

    DAG edges: Income_Expenses -> Affordability_Stress
               Social_Profile  -> Affordability_Stress
    """
    if burden is None:
        return None
    adjusted = burden * ses_modifier(socio_economic_status)
    if adjusted >= BURDEN_HIGH:
        return "high"
    if adjusted >= BURDEN_MODERATE:
        return "moderate"
    return "low"


def baseline_population(city, year):
    """
    (population, partial) the stored housing chain uses for `city` in `year`.

    City.currentPopulation is the sum of the neighborhoods imported locally,
    often far below the real city, while the household stock is whole-gemeente
    CBS, so the local sum must not be divided by a CBS household size. In order:
      1. the population stored with that year's HouseholdSize (the forecast
         median of that year, or a manually entered value);
      2. the CBS median forecast (watersupply.calculations.chain.baseline_population), when
         the city has projections;
      3. the current population, with partial=True: it only covers what is
         imported, so a demand built on it understates the city.
    The population is None when the city has none of them.

    DAG edge: Population_Growth -> Total_Population
    """
    from administrative.models import PopulationProjection
    from administrative.calculations.population import DEFAULT_SCENARIO
    from watersupply.calculations.chain import baseline_population as projected_population

    from ..models import HouseholdSize

    record = HouseholdSize.objects.filter(city=city, year=year, population__isnull=False).first()
    if record:
        return record.population, False
    if PopulationProjection.objects.filter(city=city, scenario=DEFAULT_SCENARIO).exists():
        return projected_population(city, year), False
    return (city.currentPopulation or None), True


def average_household_size(population, households):
    """Persons per private household, or None without both inputs."""
    if not population or not households:
        return None
    return population / households


def dwelling_residents(neighborhood_size, city_size):
    """
    Persons in one dwelling (Property.residents): the CBS mean household size of its neighborhood (Wijken en Buurten,
    Neighborhood.avgHouseholdSize), else the city's latest average size (HouseholdSize). None without either.

    DAG edge: Household_Size -> Property
    """
    if neighborhood_size and neighborhood_size > 0:
        return neighborhood_size
    return city_size


def residents_for_year(stored_residents, size_of_year, latest_size):
    """
    Residents of a city's dwellings in a dashboard year: the stored residents (each dwelling at its neighborhood's
    size, else the city's latest) times the city's change of average size from its latest year to `year`:

        residents(year) = stored x size(year) / size(latest)

    The neighborhoods keep their pattern and follow the city's trend. The stored value without both sizes.

    DAG edge: Household_Size -> Property
    """
    if not stored_residents or not size_of_year or not latest_size:
        return stored_residents
    return stored_residents * size_of_year / latest_size


def demand_units(population, average_size):
    """Homes needed to house `population` at `average_size` persons each (None without inputs)."""
    if population is None or not average_size:
        return None
    return round(population / average_size)


def what_if_demand(stored_demand, population, baseline_population, stored_size, size):
    """
    Dashboard demand for a population / persons-per-home what-if, never written.

        demand = stored_demand x (population / baseline_population) x (stored_size / size)

    It is a deviation from the stored baseline, so with default controls the
    dashboard equals the stored demand even when `population` only covers the
    imported neighborhoods of a city (the ratio cancels the coverage). Without a
    stored demand it falls back to population / size.
    """
    if not size:
        return stored_demand
    if stored_demand and baseline_population and stored_size and population is not None:
        return round(stored_demand * (population / baseline_population) * (stored_size / size))
    return demand_units(population, size) or stored_demand


def multi_person_size(population, households, one_person_households):
    """
    Persons per multi-person household of a municipality (CBS 86291NED):

        m = (population - one_person) / (households - one_person)

    One-person households hold one person each, so they are taken out of both
    terms. None without the three inputs or without a multi-person household.
    """
    if not population or not households or one_person_households is None:
        return None
    multi = households - one_person_households
    if multi <= 0 or population <= one_person_households:
        return None
    return (population - one_person_households) / multi


def area_household_size(rows):
    """
    Mean household size of a group of neighborhoods from their CBS Wijken en Buurten figures, weighted by households:

        s = sum(H_n x s_n) / sum(H_n)          one-person households = sum(H_n x p_n / 100)

    `rows` is [(households H_n, mean size s_n, one-person share p_n in % or None)]; rows without H_n or s_n are left
    out. Returns (s, households, persons, one-person households or None when a row has no share), or None without
    any row.

    DAG edge: Household_Size -> Property (the size below the municipality)
    """
    used = [(h, s, p) for h, s, p in rows if h and s and h > 0 and s > 0]
    if not used:
        return None
    households = sum(h for h, _, _ in used)
    persons = sum(h * s for h, s, _ in used)
    one_person = (sum(h * p / 100.0 for h, _, p in used)
                  if all(p is not None for _, _, p in used) else None)
    return persons / households, households, persons, one_person


def multi_person_size_from_mean(average_size, one_person_pct):
    """
    Persons per multi-person household of an area from its mean household size and its share of one-person
    households (CBS Wijken en Buurten per buurt):

        m = (average_size - p) / (1 - p)          p = one_person_pct / 100

    One-person households hold one person each. None without both inputs or without multi-person households.
    """
    if one_person_pct is None or not average_size:
        return None
    p = min(max(one_person_pct, 0.0), 100.0) / 100.0
    if p >= 1.0:
        return None
    return (average_size - p) / (1.0 - p)


def living_alone_share(one_person_households, residents):
    """Share (0-1) of the residents who live alone: each one-person household holds one person."""
    if not one_person_households or not residents:
        return None
    return min(one_person_households / residents, 1.0)


def alone_demand_factor(average_size, alone_share, multi_size):
    """
    Factor on the demand (residents / average size) for a neighborhood whose share
    of residents living alone is `alone_share`, against the municipality:

        homes = share x R + (1 - share) x R / m          (R residents)
        factor = homes / (R / average_size) = average_size x (share + (1 - share) / m)

    It is 1 when the neighborhood has the municipality's share (the average is then
    already right) and above 1 when more residents live alone (each takes a whole
    home). 1.0 without the inputs, so the dashboard falls back to the average alone.
    """
    if not average_size or alone_share is None or not multi_size:
        return 1.0
    share = min(max(alone_share, ALONE_MIN / 100.0), ALONE_MAX / 100.0)
    return average_size * (share + (1.0 - share) / multi_size)


def household_split(residents, homes, alone_share):
    """
    (single, other_homes, other_size): `homes` split into one-person homes (the
    residents living alone, housed first) and the others.

        single     = min(residents x share, homes)
        other_size = (residents - single) / (homes - single)

    The other homes hold more than the plain average because the average already
    counts the one-person homes. `other_size` is None when no home is left;
    all None without residents or homes.
    """
    if not residents or not homes:
        return None, None, None
    share = min(max(alone_share or 0.0, ALONE_MIN / 100.0), ALONE_MAX / 100.0)
    single = min(round(residents * share), homes)
    other = homes - single
    return single, other, ((residents - single) / other if other else None)


def housed_residents(dwellings, residents, homes, alone_share=None):
    """
    Residents the `dwellings` house, never more than the `residents` there are.

    One-person homes are filled first, every other dwelling holds `other_size`
    (household_split). Dwellings beyond the occupied `homes` stand empty, so the
    stock cannot house more than the residents (BAG alone would give dwellings x
    average size, more than the population).
    """
    if not dwellings or not residents or not homes:
        return 0
    single, _, other_size = household_split(residents, homes, alone_share)
    used_single = min(single, dwellings)
    capacity = used_single + (dwellings - used_single) * (other_size or 0.0)
    return round(min(capacity, residents))


def dwelling_gap(needed, stock):
    """
    Homes still to build for a population: needed - stock (negative = surplus).
    None without both.

    DAG edge: Housing_Demand -> Housing_Gap (scenario runs)
    """
    if needed is None or stock is None:
        return None
    return needed - stock


# ── House prices: CBS WOZ level ─────────────────────────────────────
#
#   woz_per_sqm   = mean WOZ value of the area's dwellings / their mean floor area
#
# The WOZ value is the CBS mean (rounded to 1 000 EUR for the neighborhood tables, only for regions
# with at least 20 dwellings and a WOZ value for 85 % of them). The newest table year available is
# used as it is: no valuation-date shift is applied. The floor area is the BAG usable area
# (oppervlakte, builtup.Property.livingArea else grossArea) of the dwellings of the area: a ratio of
# two means, not a mean of per-dwelling ratios.

# Smallest and largest plausible mean dwelling area (m2) for the ratio above: the
# lower bound is the Bbl minimum (MIN_DWELLING_AREA_SQM); 500 m2 only guards
# against a broken area column.
WOZ_AREA_MAX_SQM = 500.0

WOZ_METHOD = "mean WOZ / mean BAG dwelling area (v1)"


def woz_per_sqm(avg_woz_eur, mean_area_sqm):
    """
    WOZ value per m2 of floor area, EUR/m2. None without both inputs or when the
    mean area is outside [MIN_DWELLING_AREA_SQM, WOZ_AREA_MAX_SQM].
    """
    if not avg_woz_eur or not mean_area_sqm or avg_woz_eur <= 0:
        return None
    if not MIN_DWELLING_AREA_SQM <= mean_area_sqm <= WOZ_AREA_MAX_SQM:
        return None
    return avg_woz_eur / mean_area_sqm


# ── House price index: base year and extrapolation ──────────────────
#
#   index_t   = 100 x level_t / level_base                     (observed years, base year = 100)
#   ln(index) = a + b x year    (least squares over the last HPI_TREND_YEARS observed years)
#   g_recent  = exp(b) - 1                                     (the recent growth rate)
#   g_long    = (index_last / index_first)^(1 / years) - 1     (the average growth over the whole observed series)
#   g_k       = g_long + (g_recent - g_long) x 0.5^(k / HPI_FADE_HALF_LIFE_YEARS)     k = years after the last observed year
#   index_k   = index_(k-1) x (1 + g_k)                        up to HPI_END_YEAR
#
# The recent trend (a boom, or a slump) is not repeated for 75 years: the growth rate fades from the recent trend
# towards the long-run average of the observed series, halfway after HPI_FADE_HALF_LIFE_YEARS. The long-run rate is
# the dashboard's slider (default: the average of the observed series, 1995-2025 for the CBS national index).
# It is a trend continuation, not a forecast: no demand, income, interest-rate or affordability feedback.

HPI_BASE_YEAR = 2019
HPI_END_YEAR = 2100
HPI_TREND_YEARS = 10          # observed years the recent growth rate is fitted on
HPI_WINDOW_YEARS = 5          # years the dashboard chart shows at a time (centred on the scenario year)
HPI_MIN_TREND_POINTS = 3      # fewer observed years give no trend, hence no projection
# Years until the recent growth has faded halfway to the long-run rate. A modelling assumption (no published
# value): the recent 10-year boom is mostly gone after two half-lives (10 years), the near term stays close to it.
# A calibration parameter to test in a sensitivity run, not a measured value.
HPI_FADE_HALF_LIFE_YEARS = 5
HPI_LONG_RUN_MIN, HPI_LONG_RUN_MAX = 0.0, 10.0   # % per year, range of the dashboard's long-run growth slider
HPI_METHOD = ("area WOZ value per m2 rebased to the base year, carried on with the national CBS index, whose growth fades "
              "from the last-10-years trend to the long-run average with a 5-year half-life, to 2100 (v3)")


def rebase_index(series, base_year=HPI_BASE_YEAR):
    """
    [(year, level)] -> [(year, index)] with the level of `base_year` = 100, sorted by year.
    Empty when the series has no positive level in the base year.
    """
    levels = {year: value for year, value in series if value is not None}
    base = levels.get(base_year)
    if not base or base <= 0:
        return []
    return [(year, round(100.0 * value / base, 2)) for year, value in sorted(levels.items()) if value > 0]


def trend_growth(index_points, trend_years=HPI_TREND_YEARS):
    """
    Annual log growth rate b of the last `trend_years` observed years (OLS of ln(index) on the year);
    None with fewer than HPI_MIN_TREND_POINTS points.
    """
    import math

    points = sorted(index_points)[-trend_years:]
    if len(points) < HPI_MIN_TREND_POINTS:
        return None
    xs, ys = [p[0] for p in points], [math.log(p[1]) for p in points]
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    spread = sum((x - mean_x) ** 2 for x in xs)
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / spread


def long_run_growth(index_points):
    """Average annual growth (%) over the whole observed series, first to last year; None under two years."""
    points = sorted(index_points)
    if len(points) < 2 or points[-1][0] == points[0][0] or points[0][1] <= 0:
        return None
    years = points[-1][0] - points[0][0]
    return ((points[-1][1] / points[0][1]) ** (1.0 / years) - 1.0) * 100.0


def faded_growth(recent_pct, long_run_pct, k, half_life=HPI_FADE_HALF_LIFE_YEARS):
    """Annual growth (%) `k` years after the last observed year: the recent rate fading to the long-run one."""
    return long_run_pct + (recent_pct - long_run_pct) * 0.5 ** (k / half_life)


def hpi_curve(series, base_year=HPI_BASE_YEAR, end_year=HPI_END_YEAR, long_run_pct=None):
    """
    The house price index curve of a [(year, level)] series: the observed years rebased to `base_year` = 100 and
    the growth extrapolated year by year to `end_year` (recent trend fading to `long_run_pct`, default the average
    growth of the whole observed series).

    Returns None without a base-year level; {"observed", "projected", "recent_pct", "long_run_pct",
    "long_run_default_pct", "growth_pct" (= recent_pct), "half_life", "base_year", "method"} otherwise, with an empty
    `projected` (and no rates) when there are too few years for a trend.
    Reads stored values only (the stored index or the CBS WOZ value per m2); no DAG edge.
    """
    import math

    observed = rebase_index(series, base_year)
    if not observed:
        return None
    b = trend_growth(observed)
    default = long_run_growth(observed)
    last_year, last_value = observed[-1]
    out = {"observed": observed, "projected": [], "base_year": base_year, "method": HPI_METHOD, "source": "series",
           "half_life": HPI_FADE_HALF_LIFE_YEARS, "recent_pct": None, "growth_pct": None, "long_run_pct": None,
           "long_run_default_pct": None if default is None else round(default, 2)}
    if b is None or default is None:
        return out
    recent = (math.exp(b) - 1.0) * 100.0
    long_run = default if long_run_pct is None else long_run_pct
    value, projected = last_value, []
    for k, year in enumerate(range(last_year + 1, end_year + 1), start=1):
        value *= 1.0 + faded_growth(recent, long_run, k) / 100.0
        projected.append((year, round(value, 2)))
    out.update(projected=projected, recent_pct=round(recent, 2), growth_pct=round(recent, 2),
               long_run_pct=round(long_run, 2))
    return out


def hpi_local_curve(series, national, base_year=HPI_BASE_YEAR):
    """
    The curve of an area: its own observed [(year, level)] series (the CBS WOZ value per m2 of its neighborhoods)
    rebased to `base_year` = 100, carried beyond its last observed year with the year-on-year change of the national
    curve `national` (hpi_curve of the national index: observed national years, then the faded extrapolation).

        index_y = index_last x national_y / national_last          for y after the area's last observed year

    None without a base-year level of the area or without a national curve covering its last year.
    """
    observed = rebase_index(series, base_year)
    if not observed or not national:
        return None
    nat = {**dict(national["observed"]), **dict(national["projected"])}
    last_year, last_value = observed[-1]
    reference = nat.get(last_year)
    if not reference:
        return None
    projected = [(year, round(last_value * nat[year] / reference, 2)) for year in sorted(nat) if year > last_year]
    return {**national, "observed": observed, "projected": projected, "source": "area"}


def hpi_at(curve, year):
    """
    (index, previous index, projected?) of a curve at `year`; (None, None, False) outside the curve.
    The previous index is that of year - 1, None when the curve does not cover it.
    """
    if not curve:
        return None, None, False
    values = {y: v for y, v in curve["observed"]}
    projected = {y: v for y, v in curve["projected"]}
    value = values.get(year, projected.get(year))
    previous = values.get(year - 1, projected.get(year - 1))
    return value, previous, year in projected and year not in values


def hpi_price_factor(curve, year, base_year):
    """
    Factor on a modelled price per m2 for the scenario `year`: the house price index of `year` over that of
    `base_year`, the WOZ year the price fit was calibrated on. 1.0 without a curve or a value for either year.

        price_year = price_stored x I_year / I_base_year

    DAG edge: House_Price_Index -> Property (dashboard path; the stored price stays at the fit's WOZ year)
    """
    value, _, _ = hpi_at(curve, year)
    base, _, _ = hpi_at(curve, base_year)
    if not value or not base:
        return 1.0
    return value / base


# ── Mortgage: historical rate and monthly payment ───────────────────
#
#   rate_y    = the year's mean of the monthly rates of MORTGAGE_HEADLINE (DNB MFI statistics)
#   payment   = L x r / (1 - (1 + r)^-n),  r = rate / 12 / 100,  n = 12 x term (years)

MORTGAGE_RATE_MIN, MORTGAGE_RATE_MAX = 0.0, 10.0   # % per year; the slider range and the card's bar cap
# the series the slider starts from (housing.MortgageRate): all loans for house purchase, new business, all fixation periods
MORTGAGE_HEADLINE = {"instrument": "Loans for house purchasing - Total", "flowType": "New business",
                     "maturity": "Total", "rateFixation": "Total"}
MORTGAGE_DEFAULT_TERM_YEARS = 30                   # the Dutch standard annuity term, when no recorded mortgage gives one


def mortgage_rate_at(rates, year):
    """
    (rate %, year it belongs to) of {year: rate}: that of `year`, else the latest earlier year; (None, None)
    when there is none.
    """
    usable = [y for y, r in rates.items() if r is not None and y <= year]
    if not usable:
        return None, None
    best = max(usable)
    return rates[best], best


def annuity_payment(loan, rate_pct, term_years=MORTGAGE_DEFAULT_TERM_YEARS):
    """Monthly payment of an annuity mortgage, EUR; None without a loan or a term. A zero rate repays linearly."""
    if not loan or not term_years or rate_pct is None:
        return None
    n = 12 * term_years
    r = rate_pct / 100.0 / 12.0
    return loan / n if r == 0 else loan * r / (1.0 - (1.0 + r) ** -n)


# ── Median mortgage payment of a neighborhood (the affordability burden's owner cost) ──
#
#   loan    = MORTGAGE_LTV x median house price (the neighborhood's mean WOZ value)
#   payment = annuity_payment(loan, rate, term)    rate = the year's DNB new-business rate (the dashboard slider)

# Loan-to-value of the median home. 100 % is the legal maximum for a Dutch mortgage on market value since 1 January
# 2018 (Rijksoverheid); a lower value models a down payment. Not measured: a calibration parameter.
MORTGAGE_LTV = 1.0
MORTGAGE_PAYMENT_METHOD = "annuity on LTV x WOZ value, DNB new-business rate of the year (v1)"


def median_mortgage(house_price, rate_pct, term_years=MORTGAGE_DEFAULT_TERM_YEARS, ltv=MORTGAGE_LTV):
    """
    Monthly mortgage payment on the neighborhood's median home, EUR: an annuity on `ltv` x the house price at the
    yearly rate. None without a price or a rate (the caller keeps the stored value).

    DAG edges: Property -> Mortgage
               Central_Bank -> Mortgage
    """
    if not house_price or house_price <= 0 or rate_pct is None:
        return None
    payment = annuity_payment(house_price * ltv, rate_pct, term_years)
    return round(payment, 2) if payment else None


def mean_rental_share(other_shares):
    """Mean rental share (%, 0-100) of the other neighborhoods' records; None without any."""
    shares = [s for s in other_shares if s is not None]
    return sum(shares) / len(shares) if shares else None


def burden_income(median_income, income_source, one_person_pct, average_size):
    """
    (yearly household income the burden divides by, equivalence factor used). An imported CBS income (`income_source`
    set) is standardised to a one-person household, so it is multiplied by the factor of the neighborhood's mean
    household (mean_equivalence_scale), as the Population panel does. A typed income is already per household, and
    without the household figures the income stays as stored (factor None).

    DAG edge: Income_Expenses -> Affordability_Stress
    """
    scale = mean_equivalence_scale(one_person_pct, average_size) if income_source else None
    if not median_income or scale is None:
        return median_income, None
    return median_income * scale, scale


def affordability_burdens(income, rent, mortgage, rental_share_pct, socio_economic_status, factors, utilities=None):
    """
    The stored equation of HousingAffordability.save(), once, for the record and for the dashboard's rate slider:
    {'burden', 'renter', 'owner', 'split', 'level'} (shares of the income, 0.3 = 30 %). The burden is the
    tenure-split one (tenure_burdens) when `factors` and both costs exist, else the blended one
    (housing_cost_burden of monthly_housing_cost); the level is None without a burden.
    `utilities` (monthly_utilities) is added to the rent and to the mortgage; without a rent or a mortgage there
    is no burden.

    DAG edges: Income_Expenses -> Affordability_Stress
               Water_Tariff_Afford -> Income_Expenses
               Energy_Cost     -> Income_Expenses
               Mortgage        -> Affordability_Stress
               Social_Profile  -> Affordability_Stress
    """
    if utilities:
        rent = rent + utilities if rent and rent > 0 else rent
        mortgage = mortgage + utilities if mortgage and mortgage > 0 else mortgage
    renter, owner, split = tenure_burdens(rent, mortgage, income, rental_share_pct, factors)
    burden = split if split is not None else housing_cost_burden(
        monthly_housing_cost(rent, mortgage, rental_share_pct), income)
    return {'burden': burden, 'renter': renter, 'owner': owner, 'split': split is not None,
            'level': affordability_stress_level(burden, socio_economic_status)}


def what_if_affordability(records, rate_pct):
    """
    The affordability of `records` (calculate_affordability()['records']) at the mortgage rate `rate_pct` (the
    dashboard slider; nothing is written): the mortgage payment of each is median_mortgage at that rate (the stored
    payment when it has no house price) and its burden and level follow from affordability_burdens. A record whose
    inputs give no level keeps its stored one. Returns {'stress_distribution', 'avg_mortgage', 'avg_burden_pct',
    'avg_renter_burden_pct', 'avg_owner_burden_pct'}; averages are None without values.

    DAG edges: Mortgage -> Affordability_Stress
               Mortgage -> Income_Expenses
    """
    distribution = {'low': 0, 'moderate': 0, 'high': 0}
    mortgages, burdens, renters, owners = [], [], [], []
    for r in records:
        payment = median_mortgage(r['house_price'], rate_pct, r.get('term') or MORTGAGE_DEFAULT_TERM_YEARS)
        mortgage = payment if payment is not None else r['mortgage']
        result = affordability_burdens(r['income'], r['rent'], mortgage, r['share'], r['ses'], r['factors'],
                                       r.get('utilities'))
        level = result['level'] or r.get('level')
        if level in distribution:
            distribution[level] += 1
        for values, value in ((mortgages, mortgage), (burdens, result['burden']),
                              (renters, result['renter']), (owners, result['owner'])):
            if value is not None:
                values.append(value)

    def mean(values, scale=1.0, places=1):
        return round(sum(values) / len(values) * scale, places) if values else None

    return {'stress_distribution': distribution, 'avg_mortgage': mean(mortgages, places=2),
            'avg_burden_pct': mean(burdens, 100), 'avg_renter_burden_pct': mean(renters, 100),
            'avg_owner_burden_pct': mean(owners, 100)}


# ── Households: composition, income and stress per dwelling ─────────────────────
#
#   persons   one-person at the neighborhood's CBS share of households, else a couple with children
#   class     low / middle / high income class (national 40 % / 40 % / 20 %), a seeded draw at the neighborhood's CBS shares
#   scale     = CBS equivalence factor of the adults and children (table A.1; sqrt(adults + 0.8 children) outside it)
#   income_y  = standardised income of the neighborhood in year y x class factor x scale x tenure factor
#   cost      = rent x rent index (renters)  |  annuity on price x price index at the rate (owners)
#   burden    = 12 x cost / income_y ;  level = affordability_stress_level(burden, SES)
#
# The standardised income is the CBS "gestandaardiseerd inkomen" (HousingAffordability.medianIncome of an imported
# record): the household's disposable income corrected for its size and make-up. Multiplying by the scale gives the
# income of the household itself, so a couple with no children has 1.37 times the income of a person alone, not twice.
# The class factor spreads the households of a neighborhood around its mean (class_factors keeps the mean).

HOUSEHOLD_SEED = 1      # default seed of the composition draw; stored with every household
HOUSEHOLD_METHOD = "seeded draw per neighborhood: one-person at the CBS share, else a couple with children at the CBS multi-person size (v2)"
ADULTS_MULTI = 2        # a multi-person household is a couple; single parents and shared homes are not distinguished (CBS gives no split per buurt)
# CBS equivalence factors (CBS, Materiele welvaart in Nederland 2020, annex A, table A.1: empirical, from the Budgetonderzoek
# 1995-2000; https://longreads.cbs.nl/materiele-welvaart-in-nederland-2020/bijlagen). {(adults, children under 18): factor};
# outside the table CBS uses E = sqrt(adults + 0.8 children), which reproduces its cells for three and four adults.
CBS_EQUIVALENCE = {
    (1, 0): 1.00, (1, 1): 1.33, (1, 2): 1.51, (1, 3): 1.76, (1, 4): 1.95,
    (2, 0): 1.37, (2, 1): 1.67, (2, 2): 1.88, (2, 3): 2.06, (2, 4): 2.28,
    (3, 0): 1.73, (3, 1): 1.95, (3, 2): 2.14, (3, 3): 2.32, (3, 4): 2.49,
    (4, 0): 2.00, (4, 1): 2.19, (4, 2): 2.37, (4, 3): 2.53, (4, 4): 2.68,
}
CBS_EQUIVALENCE_CHILD_WEIGHT = 0.8
EQUIVALENCE_SOURCE = "CBS equivalence factors (Materiele welvaart in Nederland 2020, table A.1)"


def equivalence_scale(adults, children):
    """CBS equivalence factor of a household: its disposable income / its standardised income (1 for a person alone)."""
    import math

    adults, children = max(adults, 1), max(children, 0)
    if (adults, children) in CBS_EQUIVALENCE:
        return CBS_EQUIVALENCE[(adults, children)]
    return math.sqrt(adults + CBS_EQUIVALENCE_CHILD_WEIGHT * children)


# Income classes: the households of a neighborhood are the national bottom 40 %, middle 40 % or top 20 % of the disposable
# household income (CBS Kerncijfers wijken en buurten: shares k_40HuishoudensMetLaagsteInkomen / k_20HuishoudensMetHoogsteInkomen).
# The class means are the national means of the standardised income of the deciles (CBS 83739NED; low = deciles 1-4,
# middle = 5-8, high = 9-10). The CBS shares are classed by household income and the means by standardised income: an
# approximation. A class is drawn independently of the household's make-up.
INCOME_CLASSES = ("low", "middle", "high")
CLASS_DECILES = {"low": (1, 2, 3, 4), "middle": (5, 6, 7, 8), "high": (9, 10)}


def class_means(decile_means):
    """{class: national mean standardised income} from {decile 1-10: mean}; None without all ten deciles."""
    if not decile_means or any(decile_means.get(d) is None for d in range(1, 11)):
        return None
    return {name: sum(decile_means[d] for d in deciles) / len(deciles) for name, deciles in CLASS_DECILES.items()}


def class_shares(low_pct, high_pct):
    """{class: share 0-1} of a neighborhood from the % of its households in the national low 40 % and top 20 %; None without both."""
    if low_pct is None or high_pct is None:
        return None
    low, high = min(max(low_pct, 0.0), 100.0) / 100.0, min(max(high_pct, 0.0), 100.0) / 100.0
    if low + high > 1.0:
        low, high = low / (low + high), high / (low + high)
    return {"low": low, "middle": 1.0 - low - high, "high": high}


def class_factors(shares, means):
    """
    {class: factor} on the neighborhood's standardised income: the class mean over the national mean, rescaled so that
    the share-weighted mean of the factors is 1 (the spread redistributes the neighborhood's mean income, it does not change
    it). None without shares or means.
    """
    if not shares or not means:
        return None
    national = sum(means[n] * len(CLASS_DECILES[n]) for n in means) / 10.0
    relative = {name: means[name] / national for name in means}
    scale = sum(shares[name] * relative[name] for name in relative)
    return {name: relative[name] / scale for name in relative} if scale > 0 else None


def draw_income_classes(pks, shares, seed, key):
    """{dwelling pk: class} of the dwellings `pks` of one neighborhood: a seeded draw, as many low and high as the shares say (rounding as in rented_count)."""
    import random

    if not shares:
        return {}
    ordered = sorted(pks)
    rng = random.Random(f"{seed}:income-class:{key}")
    low = rented_count(len(ordered), shares["low"] * 100.0, rng)
    high = min(rented_count(len(ordered), shares["high"] * 100.0, rng), len(ordered) - low)
    order = rng.sample(ordered, len(ordered))
    low_set, high_set = set(order[:low]), set(order[low:low + high])
    return {pk: "low" if pk in low_set else "high" if pk in high_set else "middle" for pk in ordered}


def draw_households(pks, one_person_pct, multi_size, seed, key):
    """
    {dwelling pk: (adults, children)} of the dwellings `pks` of one area (`key` = its neighborhood id), a seeded draw:
    as many one-person households as `one_person_pct` (% of households) says, all others a couple whose children are
    drawn so that the mean household size is `multi_size` (floor, with the fraction rounded up by a draw: no bias over
    many households). None without a share; a missing `multi_size` gives childless couples.
    """
    import random

    if one_person_pct is None:
        return None
    ordered = sorted(pks)
    rng = random.Random(f"{seed}:household:{key}")
    alone = set(rng.sample(ordered, rented_count(len(ordered), one_person_pct, rng)))
    mean_children = max((multi_size or ADULTS_MULTI) - ADULTS_MULTI, 0.0)
    whole = int(mean_children)
    drawn = {}
    for pk in ordered:
        if pk in alone:
            drawn[pk] = (1, 0)
        else:
            drawn[pk] = (ADULTS_MULTI, whole + (1 if rng.random() < mean_children - whole else 0))
    return drawn


# Income projection: the trend of the neighborhood's own history, shrunk toward the municipality's median trend.
INCOME_TREND_MIN_YEARS = 3          # fewer observed years give no trend: the last value is held
INCOME_SHRINK_YEARS = 6             # weight of the own trend = n / (n + 6): six years count half. A calibration parameter
INCOME_GROWTH_MIN, INCOME_GROWTH_MAX = -2.0, 6.0   # % per year, clamp of the projected growth
INCOME_METHOD = "log-linear trend of the CBS history, shrunk toward the municipality's median trend, clamped (v1)"


def income_growth(series):
    """
    (growth % per year, R2, n) of the log-linear least-squares trend of [(year, income)] with at least
    INCOME_TREND_MIN_YEARS positive values; (None, None, n) otherwise.
    """
    import math

    points = [(y, math.log(v)) for y, v in series if v and v > 0]
    n = len(points)
    if n < INCOME_TREND_MIN_YEARS or len({y for y, _ in points}) < 2:
        return None, None, n
    mean_y = sum(y for y, _ in points) / n
    mean_l = sum(l for _, l in points) / n
    sxx = sum((y - mean_y) ** 2 for y, _ in points)
    slope = sum((y - mean_y) * (l - mean_l) for y, l in points) / sxx
    ss_tot = sum((l - mean_l) ** 2 for _, l in points)
    ss_res = sum((l - (mean_l + slope * (y - mean_y))) ** 2 for y, l in points)
    r2 = 1.0 - ss_res / ss_tot if ss_tot else 1.0
    return 100.0 * (math.exp(slope) - 1.0), r2, n


def income_trend(series, prior_growth_pct=None):
    """
    The projection of a neighborhood's household income: {'last_year', 'last_income', 'growth_pct', 'own_growth_pct',
    'r2', 'n', 'method'} from [(year, income)]; None without a value. The growth is the own trend shrunk toward
    `prior_growth_pct` (the municipality's median own growth) with weight n / (n + INCOME_SHRINK_YEARS), then clamped
    to [INCOME_GROWTH_MIN, INCOME_GROWTH_MAX]; without a trend the income is held (0 %).
    """
    values = sorted((y, v) for y, v in series if v and v > 0)
    if not values:
        return None
    own, r2, n = income_growth(values)
    if own is None:
        growth = 0.0
    else:
        weight = n / (n + INCOME_SHRINK_YEARS)
        growth = own if prior_growth_pct is None else weight * own + (1.0 - weight) * prior_growth_pct
        growth = min(max(growth, INCOME_GROWTH_MIN), INCOME_GROWTH_MAX)
    return {'last_year': values[-1][0], 'last_income': values[-1][1], 'growth_pct': growth,
            'own_growth_pct': own, 'r2': r2, 'n': n, 'method': INCOME_METHOD}


def income_at(observed, trend, year):
    """
    (income, projected) of a neighborhood in `year`: the observed value of that year; the closest earlier observed one
    inside the history; after the last observed year the last value grown by the trend (projected = True). (None, False) without a trend.

    DAG edge: Income_Expenses -> Affordability_Stress (income of the scenario year)
    """
    if not trend:
        return None, False
    if year in observed:
        return observed[year], False
    if year > trend['last_year']:
        return trend['last_income'] * (1.0 + trend['growth_pct'] / 100.0) ** (year - trend['last_year']), True
    earlier = [y for y in observed if y <= year]
    return (observed[max(earlier)] if earlier else observed[min(observed)]), False


def household_income(adults, children, standardised_income, tenure_factor=1.0, class_factor=1.0):
    """
    The household's own yearly disposable income: standardised income x income-class factor x CBS equivalence factor x
    the factor of its tenure (tenure_income_factors). None without a standardised income.

    DAG edge: Income_Expenses -> Affordability_Stress
    """
    if not standardised_income:
        return None
    return standardised_income * (class_factor or 1.0) * equivalence_scale(adults, children) * (tenure_factor or 1.0)


def household_stress(adults, children, standardised_income, cost, ses, tenure_factor=1.0, class_factor=1.0):
    """
    (burden, level) of one household: 12 x its monthly housing cost over its own income (household_income); the level
    follows the SES-scaled bands. (None, None) without a cost or an income.

    DAG edges: Income_Expenses -> Affordability_Stress
               Mortgage        -> Affordability_Stress
               Social_Profile  -> Affordability_Stress
    """
    income = household_income(adults, children, standardised_income, tenure_factor, class_factor)
    if not income or not cost:
        return None, None
    burden = housing_cost_burden(cost, income)
    return burden, affordability_stress_level(burden, ses)


# Demographia International Housing Affordability (Median Multiple) categories: (upper bound, key, label, status).
# Cox, W. (2025). Demographia International Housing Affordability, 2025 Edition: 3.0 & under, 3.1-4.0, 4.1-5.0,
# 5.1-8.9, 9.0 & over. The published multiples have one decimal, so a ratio is rounded to one decimal before banding.
PTI_BANDS = (
    (3.0, "affordable", "Affordable", "ok"),
    (4.0, "moderate", "Moderately unaffordable", "warn"),
    (5.0, "serious", "Seriously unaffordable", "warn"),
    (8.9, "severe", "Severely unaffordable", "bad"),
    (float("inf"), "impossible", "Impossibly unaffordable", "critical"),
)
PTI_MARKS = (3.0, 5.0, 8.9)   # the ruler's scale marks: the affordable, serious and severe upper bounds
PTI_SCALE_YEARS = 24     # the card's ruler: one cell per year of income (price + interest reaches ~2-3x the price)


def pti_band(ratio):
    """{'key', 'label', 'status'} of the Demographia category of a median multiple; None without one."""
    if not ratio:
        return None
    ratio = round(ratio, 1)
    for upper, key, label, status in PTI_BANDS:
        if ratio <= upper:
            return {"key": key, "label": label, "status": status}


def price_to_income(prices, incomes):
    """
    The median multiple (Demographia): median dwelling price / median yearly household income; None without either.

    DAG edges: Income_Expenses -> Affordability_Stress
    """
    price, income = median([p for p in prices if p]), median([i for i in incomes if i])
    return price / income if price and income else None


# ── Price + interest to income: what a buyer actually pays for the median home ──
#
#   factor          = (1 - LTV) + 12 n x annuity_payment(LTV, rate, n)     (per euro of price: down payment + every
#                                                                            monthly payment, principal + interest)
#   cost-to-income  = factor x price-to-income
#
# The category stays Demographia's, taken on the price multiple it was defined for (the bands are not cited for a cost
# including interest): on the cost ruler its boundaries sit at 3.0 x factor, 4.0 x factor and 5.0 x factor.

def purchase_cost_factor(rate_pct, term_years=MORTGAGE_DEFAULT_TERM_YEARS, ltv=MORTGAGE_LTV):
    """
    Total cost of buying a home per euro of its price: the down payment (1 - ltv) plus all annuity payments on the loan
    (ltv; principal + interest) over the term. 1.0 at a zero rate; None without a rate or a term.

    DAG edge: Central_Bank -> Mortgage (the interest of the purchase)
    """
    if rate_pct is None or not term_years:
        return None
    paid = 12 * term_years * annuity_payment(ltv, rate_pct, term_years) if ltv else 0.0
    return (1.0 - ltv) + paid


def cost_to_income(price_multiple, rate_pct, term_years=MORTGAGE_DEFAULT_TERM_YEARS, ltv=MORTGAGE_LTV):
    """
    Years of median household income that buying the median home costs, price + mortgage interest:
    price_to_income x purchase_cost_factor. None without a price multiple or a rate.

    DAG edges: Income_Expenses -> Affordability_Stress
               Mortgage        -> Affordability_Stress
    """
    factor = purchase_cost_factor(rate_pct, term_years, ltv)
    return price_multiple * factor if price_multiple and factor else None


def household_distribution(households, areas, year, rate_pct, rent_factor=1.0, price_factor=1.0,
                           term_years=MORTGAGE_DEFAULT_TERM_YEARS, ltv=MORTGAGE_LTV):
    """
    The affordability stress of every household of a unit in `year` (the dashboard card; nothing is written).

    `households`: [{'area', 'adults', 'children', 'income_class', 'rented', 'rent', 'price'}] (rent = monthly rent of a
    rented dwelling, price = EUR of an owner-occupied one); `areas`: {area: {'observed', 'trend', 'ses', 'renter_factor',
    'owner_factor', 'class_factors'}} (observed income by year, income_trend, SES score, tenure income factors, income-class factors). Rents follow the rent
    index (`rent_factor`), prices the price index (`price_factor`), the owners' payment is median_mortgage at `rate_pct`.
    Returns {'households', 'levels', 'earners' ({1|2: levels}), 'classes' ({class: levels}), 'mean_burden_pct', 'projected',
    'skipped', 'incomes'}; a household without income or cost is only counted in 'skipped'. 'incomes' are the medians of the
    year (EUR, rounded): {'household' (the households' own incomes), 'standardised' (the neighborhoods' standardised
    incomes), 'classes' ({class: median}), 'price' (median dwelling price x the price index), 'price_to_income'
    (price_to_income of all dwellings with an income: owners and renters), 'purchase_cost' (median price x
    purchase_cost_factor: price + interest at `rate_pct`), 'cost_to_income' (cost_to_income)}. 'mortgage' is the owners' side of the year:
    {'payment' (median monthly annuity, EUR), 'loan' (median loan = ltv x indexed price), 'owners' (owner-occupied dwellings
    with a price)}; 'tenure_burden_pct' the mean burden of renters and of owners ({'renter', 'owner'}, % or None).
    """
    levels = {'low': 0, 'moderate': 0, 'high': 0}
    earners = {1: dict(levels), 2: dict(levels)}
    classes = {name: dict(levels) for name in INCOME_CLASSES}
    burdens, skipped, projected = [], 0, False
    payments, loans, tenure_burdens_ = [], [], {'renter': [], 'owner': []}
    own_incomes, prices, class_incomes = [], [], {name: [] for name in INCOME_CLASSES}
    income_cache = {}
    for h in households:
        area = areas.get(h['area'])
        if area is None:
            skipped += 1
            continue
        if h['area'] not in income_cache:
            income_cache[h['area']] = income_at(area['observed'], area['trend'], year)
        income, was_projected = income_cache[h['area']]
        if h['rented']:
            cost = h['rent'] * rent_factor if h.get('rent') else None
            factor = area.get('renter_factor')
        else:
            cost = median_mortgage(h['price'] * price_factor, rate_pct, term_years, ltv) if h.get('price') else None
            factor = area.get('owner_factor')
            if cost:
                payments.append(cost)
                loans.append(ltv * h['price'] * price_factor)
        class_factor = (area.get('class_factors') or {}).get(h.get('income_class'), 1.0)
        own = household_income(h['adults'], h['children'], income, factor, class_factor)
        if own:
            projected = projected or was_projected
            own_incomes.append(own)
            if h.get('income_class') in class_incomes:
                class_incomes[h['income_class']].append(own)
            if h.get('price'):
                prices.append(h['price'] * price_factor)
        burden, level = household_stress(h['adults'], h['children'], income, cost, area.get('ses'), factor, class_factor)
        if level is None:
            skipped += 1
            continue
        levels[level] += 1
        earners[min(h['adults'], 2)][level] += 1
        if h.get('income_class') in classes:
            classes[h['income_class']][level] += 1
        burdens.append(burden)
        tenure_burdens_['renter' if h['rented'] else 'owner'].append(burden)

    def rounded(value):
        return round(value) if value is not None else None

    def mean_pct(values):
        return round(100.0 * sum(values) / len(values), 1) if values else None

    ratio = price_to_income(prices, own_incomes)
    factor = purchase_cost_factor(rate_pct, term_years, ltv)
    with_interest = cost_to_income(ratio, rate_pct, term_years, ltv)
    incomes = {'household': rounded(median(own_incomes)),
               'standardised': rounded(median([i for i, _ in income_cache.values() if i])),
               'classes': {name: rounded(median(values)) for name, values in class_incomes.items()},
               'price': rounded(median(prices)),
               'price_to_income': round(ratio, 2) if ratio else None,
               'purchase_cost': rounded(median(prices) * factor) if prices and factor else None,
               'cost_to_income': round(with_interest, 2) if with_interest else None}
    return {'households': sum(levels.values()), 'levels': levels, 'earners': earners, 'classes': classes,
            'mean_burden_pct': mean_pct(burdens),
            'tenure_burden_pct': {tenure: mean_pct(values) for tenure, values in tenure_burdens_.items()},
            'mortgage': {'payment': round(median(payments), 2) if payments else None,
                         'loan': rounded(median(loans)), 'owners': len(payments)},
            'projected': projected, 'skipped': skipped, 'incomes': incomes}


# ── Accessibility -> modelled price (association-based, Phase 4 of docs/ACCESSIBILITY_PLAN.md) ──
#
#   modelled = S x (1 + g) x exp( a + SUM_t beta_t T(A_t) + SUM_k gamma_k z_k + mu_c )
#
# One equation for the whole city (housing.PriceModel.prediction), calibrated on the CBS WOZ value per m2 of the
# PC6 postcode areas; a dwelling's price is that equation applied to the dwelling's own variables. The WOZ value
# of its area is not an input of the price.
#
#   a, mu_c     intercept and municipality effect of the fit (mu_c = 0 for a fit on one municipality)
#   t           a term "mode:category": how reachable one kind of amenity is (supermarket, shop, school,
#               bus stop, train station, park, ...) on foot or by bicycle; A_t is the building's value of
#               that category, 0-100 (builtup chain.category_value x 100), beta_t its coefficient: only the terms
#               that survived the redundancy and influence screening of the fit have one
#   T           the functional form of the fit: identity ("linear") or ln(1 + A)
#   z_k         the controls: the construction-era band of the building (indicators against the youngest band),
#               apartment share, rental share, energy label, socio-economic status, the dwelling's usable area and
#               the variability (standard deviation) of the digital surface model in its PC6 area; a control a
#               dwelling lacks is the fit's mean of it
#   S           Duan's smearing factor, so that the median-like exp() reproduces the level of the calibration data
#
# The betas come from a cross-section of postcode areas, so the result reads as an association, not as
# the causal effect of one amenity: it credits accessibility with everything that goes with it
# (prestige, jobs, older housing), and the WOZ value lags the market. Every modelled price carries
# PRICE_LABEL. Adding an amenity changes the A_t of the buildings near it and with them the price, through the
# same betas everywhere.

PRICE_METHOD = "hedonic city-wide equation on amenity categories, calibrated on WOZ per PC6 (v4)"
PRICE_LABEL = "association-based scenario (upper bound), not a forecast"
PRICE_FORMS = ("linear", "log1p")
TERM_SEP = ":"

SCORE_MIN, SCORE_MAX = 0.0, 100.0


def term_key(mode, category):
    """The name of one accessibility term of the price model: 'walk:supermarket'."""
    return f"{mode}{TERM_SEP}{category}"


def split_term(term):
    """(mode, category) of a term name."""
    mode, _, category = term.partition(TERM_SEP)
    return mode, category


def candidate_terms():
    """Every term the price model can use: each mode x each amenity category of the accessibility score."""
    from builtup.calculations import chain as access

    return [term_key(mode, category) for mode in access.MODES for category in access.CATEGORIES]


def term_values(distances, mode):
    """
    {term: value 0-100} of one building and mode from its stored Accessibility.distances
    ({category: [network metres to the k nearest]}). A category with no reachable amenity is 0, as in the score.
    """
    from builtup.calculations import chain as access

    return {term_key(mode, category): 100.0 * access.category_value((distances or {}).get(category), mode, omegas)
            for category, (_weight, omegas) in access.CATEGORIES.items()}


def access_transform(score, form):
    """T(A): the score as the fit entered it. None stays None."""
    import math

    if score is None:
        return None
    if form == "log1p":
        return math.log1p(max(score, SCORE_MIN))
    if form == "linear":
        return float(score)
    raise ValueError(f"unknown functional form {form!r}")


BUILDING_AGE = "buildingAge"   # year of the price - construction year (years): the age of a building, the input of the era bands
DWELLING_AREA = "dwellingArea_sqm"   # control: usable area of the dwelling (the mean of the dwellings of an area in the fit), m2
DSM_SD = "dsmSd_m"                   # control: standard deviation of the digital surface model inside the PC6 area, m (zonal.py)


def building_age(construction_year, year):
    """Age of a building in `year`: year - construction year (years); None without a construction year or a year."""
    if construction_year is None or year is None:
        return None
    return year - construction_year


# Construction-era bands of the building age (years). The price falls in steps, not along a line (a step of about
# -0.13 ln points between the 20-35 and the 35-50 band in the Enschede fit, docs/notebooks/price_model_exploration.ipynb),
# so the age enters the equation as one indicator per band against the first (reference) band. The edges are a design
# choice, chosen on the residuals of that fit, not estimates; a different set is a new, visible method.
AGE_BANDS = ((0, 20), (20, 35), (35, 50), (50, 65), (65, 85), (85, None))   # [low, high) in years
AGE_BAND_CONTROLS = tuple(f"ageBand_{low}_{'up' if high is None else high}" for low, high in AGE_BANDS[1:])


def age_band_dummies(age):
    """
    {control name: 1.0 or 0.0} of the age bands of a building age (years); the reference band (the first) has every
    indicator 0, and a negative age (built after the year of the price) counts as the first band. Every value is
    None without an age, so a dwelling without a construction year takes the fit's mean of each indicator.
    """
    if age is None:
        return {name: None for name in AGE_BAND_CONTROLS}
    age = max(float(age), 0.0)
    return {name: 1.0 if low <= age and (high is None or age < high) else 0.0
            for name, (low, high) in zip(AGE_BAND_CONTROLS, AGE_BANDS[1:])}


def has_age_bands(prediction):
    """True when the stored equation carries the construction-era bands (fits made before them have BUILDING_AGE)."""
    return any(name in (prediction.get("controls") or {}) for name in AGE_BAND_CONTROLS)


def age_effect(prediction, age):
    """ln-price contribution of a building age (years) in the stored equation: the coefficient of its era band (0 for
    the reference band), or, in a fit made before the bands, gamma_age x age. None without an age or an age control.
    The one place the age enters, so a different age form changes only this function."""
    if age is None:
        return None
    controls = prediction.get("controls") or {}
    if has_age_bands(prediction):
        dummies = age_band_dummies(age)
        return sum(controls[name] * dummies[name] for name in AGE_BAND_CONTROLS if controls.get(name) is not None)
    gamma = controls.get(BUILDING_AGE)
    return None if gamma is None else gamma * age


def building_age_factor(prediction, construction_year, year, base_year):
    """
    Factor on the modelled price per m2 of ONE building for the scenario `year`: its own age at `year` against its age
    at the fit's WOZ year `base_year`,
        factor = exp(effect(year - construction_year) - effect(base_year - construction_year)).
    1.0 when the building has no usable construction year (the equation used the fit's mean age for it, which
    does not age), the fit has no age control or a year is missing. None when the building does not exist yet
    in `year` (construction year after it).
    """
    import math

    from .price_model import CONSTRUCTION_YEAR_RANGE

    low, high = CONSTRUCTION_YEAR_RANGE
    if construction_year is None or not low <= construction_year <= high or year is None or base_year is None:
        return 1.0
    if construction_year > year:
        return None
    now, then = age_effect(prediction, year - construction_year), age_effect(prediction, base_year - construction_year)
    return 1.0 if now is None or then is None else math.exp(now - then)


def mean_age_factor(prediction, groups, year, base_year):
    """
    Factor on the mean modelled price of a set of dwellings for the scenario `year`, from `groups`
    [(construction year or None, sum of the stored prices per m2, dwellings)]: the price-weighted mean of every
    group's building_age_factor, over the buildings that exist in `year`. 1.0 without groups.

    DAG edge: Accessibility -> Property (dashboard path of the equation's age control; the stored price stays at the
    fit's WOZ year, nothing is written; the building only supplies an input)
    """
    total = scaled = 0.0
    for construction_year, price_sum, _count in groups or []:
        factor = building_age_factor(prediction, construction_year, year, base_year)
        if factor is None or price_sum is None:
            continue
        total += price_sum
        scaled += price_sum * factor
    return scaled / total if total else 1.0


CURVE_SCORE_STEP = 10      # response curve of an amenity term: score 0-100 in these steps
# Range drawn for each control, (low, high, step), in the control's own unit: the plausible span of the variable, not a
# fitted quantity (the fit stores the coefficient and the mean, not the range).
CURVE_CONTROL_RANGES = {
    BUILDING_AGE: (0, 150, 10),          # years
    "apartmentShare": (0.0, 1.0, 0.1),   # share of dwellings
    "rentalShare": (0.0, 1.0, 0.1),
    "energyLabel": (1, 11, 1),           # ordinal G = 1 ... A++++ = 11
    "ses": (-2.0, 2.0, 0.5),             # CBS standardised score
    "distCentre_km": (0, 20, 2),         # fits made before the control was dropped
    DWELLING_AREA: (30.0, 250.0, 20.0),  # m2
    DSM_SD: (0.0, 10.0, 1.0),            # m
}


def curve_variables(prediction):
    """
    The controls a response curve is drawn for: the stored controls with the age-band indicators replaced by the one
    variable they describe, BUILDING_AGE (a step curve over the age in years).
    """
    names = [name for name in (prediction.get("controls") or {}) if name not in AGE_BAND_CONTROLS]
    if has_age_bands(prediction):
        names.insert(0, BUILDING_AGE)
    return names


CURVE_POINTS = 25   # points of a curve drawn over a measured range


def response_effect(prediction, name, x):
    """
    ln-price change of one variable of the stored equation at value `x`, the others held fixed, against its
    reference: an amenity term ('walk:supermarket') against a score of 0, through the fit's form T(A),
    beta (T(x) - T(0)); a control (apartmentShare, ...) against the fit's mean of it, gamma (x - mean). The building
    age of a fit with era bands is the step function of age_effect, against its mean over the areas of the fit
    (the sum of the band coefficients times the mean of each band indicator). None for a variable the fit does not have.
    """
    form = prediction.get("form", "linear")
    terms, controls = prediction.get("terms") or {}, prediction.get("controls") or {}
    if name == BUILDING_AGE and has_age_bands(prediction):
        means = prediction.get("control_means") or {}
        return age_effect(prediction, x) - sum(controls[band] * means.get(band, 0.0)
                                               for band in AGE_BAND_CONTROLS if controls.get(band) is not None)
    if terms.get(name) is not None:
        return terms[name] * (access_transform(max(x, SCORE_MIN), form) - access_transform(SCORE_MIN, form))
    if controls.get(name) is not None:
        return controls[name] * (x - (prediction.get("control_means") or {}).get(name, 0.0))
    return None


def response_curve(prediction, name, bounds=None):
    """
    [(x, % price change)] of one variable of the stored equation (pure; no data needed):
        pct = (exp(response_effect) - 1) x 100.
    `bounds` = (low, high) is the measured range of the variable in the fit (PriceModel.spec["residual_bands"]),
    drawn in CURVE_POINTS steps; without it a term runs over the score 0-100 and a control over its
    CURVE_CONTROL_RANGES, a plausible span of mine, not an estimate. The equation is what the fit stored, so the
    curve shows its assumed shape (log1p bends, a control is a straight line in ln price), not a check of the
    data. [] for a variable the fit does not have.
    """
    import math

    if response_effect(prediction, name, 0.0) is None:
        return []
    if bounds is not None and bounds[1] > bounds[0]:
        low, high = bounds
        xs = [low + (high - low) * i / (CURVE_POINTS - 1) for i in range(CURVE_POINTS)]
    elif name in (prediction.get("terms") or {}):
        xs = list(range(int(SCORE_MIN), int(SCORE_MAX) + 1, CURVE_SCORE_STEP))
    elif name in CURVE_CONTROL_RANGES:
        low, high, step = CURVE_CONTROL_RANGES[name]
        xs = [low + i * step for i in range(int(round((high - low) / step)) + 1)]
    else:
        return []
    return [(round(x, 6), (math.exp(response_effect(prediction, name, x)) - 1.0) * 100.0) for x in xs]


def partial_residual_points(prediction, name, bands):
    """
    [(x, % price change)] of the data against the curve of `name`: each band of the variable
    (PriceModel.spec["residual_bands"][name]) at its mean value x, the curve there plus the band's mean residual,
    exp(effect(x) + mean residual) - 1. Where the dots leave the curve the equation's shape is wrong for the data.
    """
    import math

    points = []
    for band in bands or []:
        effect = response_effect(prediction, name, band["x"])
        if effect is not None:
            points.append((round(band["x"], 6), (math.exp(effect + band["residual"]) - 1.0) * 100.0))
    return points


def log_price(prediction, access, controls, city, form=None):
    """
    ln of the modelled price before smearing: a + SUM beta T(A) + SUM gamma z + mu_c, from `prediction`
    (PriceModel.prediction). `access` is {term: value}, `controls` {name: value or None}, `city` the municipality id.
    None when the equation cannot be applied: no intercept, a term without a value (the building has no stored
    accessibility), a control that neither the dwelling nor the fit has, or a municipality the fit has no effect for.
    """
    form = form or prediction.get("form", "linear")
    intercept, terms = prediction.get("intercept"), prediction.get("terms") or {}
    if intercept is None or not terms:
        return None
    total = intercept
    for term, beta in terms.items():
        value = access.get(term)
        if beta is None or value is None:
            return None
        total += beta * access_transform(value, form)
    for name, gamma in (prediction.get("controls") or {}).items():
        value = controls.get(name)
        if value is None:
            value = (prediction.get("control_means") or {}).get(name)
        if value is None or gamma is None:
            return None
        total += gamma * value
    cities = prediction.get("cities") or {}
    if cities:
        if city is None or str(city) not in cities:
            return None
        total += cities[str(city)]
    return total


def modelled_price_per_sqm(prediction, access, controls, city, form=None):
    """
    Modelled price per m2 of a dwelling, EUR/m2: association-based scenario (upper bound),
    not a forecast.

    None when the equation cannot be applied (the stored price is kept).

    DAG edge: Accessibility -> Property
    """
    import math

    value = log_price(prediction, access, controls, city, form)
    if value is None:
        return None
    return math.exp(value) * prediction.get("smearing", 1.0)


# -- tenure and rent ----------------------------------------------------------------------------------------
# Which dwellings are rented is drawn at random from the CBS rental share of the area (a PC6 postcode area, or
# the neighborhood where the area has none); the others are owner-occupied. The draw is seeded, so a rerun
# with the same stock and seed gives the same dwellings. The rent of a rented dwelling is the mean rent the
# CBS publishes for the tenants of its municipality (85950NED).

TENURE_METHOD = "random draw of the CBS rental share per PC6 area (neighborhood share where none), seeded (v1)"
RENT_METHOD = "CBS 85950NED: mean housing cost minus ancillary cost of the tenants of the landlord type, per municipality (v2)"
CORPORATION, PRIVATE = "corporation", "private"   # landlord types of Rentals.landlord
TENURE_SEED = 1   # default seed of the draw; stored with every generated row


def rent_from_housing_cost(total_cost, ancillary_cost):
    """
    Mean monthly rent of the tenants of a municipality, EUR: CBS "totale woonlasten" (gross rent plus the
    ancillary costs: energy, water, municipal levies) minus "bijkomende woonlasten". None when either is
    missing or the difference is not positive.
    """
    if total_cost is None or ancillary_cost is None:
        return None
    rent = total_cost - ancillary_cost
    return rent if rent > 0 else None


def mean_rent(corp_rent, corp_households, private_rent, private_households):
    """
    Mean rent of all tenants: the household-weighted mean of the two landlord types, the plain mean when
    a household count is missing, the one rent there is when the other is missing.
    """
    parts = [(r, h) for r, h in ((corp_rent, corp_households), (private_rent, private_households)) if r is not None]
    if not parts:
        return None
    weight = sum(h or 0 for _, h in parts)
    if any(h is None for _, h in parts) or not weight:
        return sum(r for r, _ in parts) / len(parts)
    return sum(r * h for r, h in parts) / weight


def corporation_share_pct(corp_households, private_households):
    """Share of the tenant households that rent from a housing corporation, % (None without both counts)."""
    if corp_households is None or private_households is None or not corp_households + private_households:
        return None
    return 100.0 * corp_households / (corp_households + private_households)


def market_rent(rent_per_sqm, area_sqm):
    """Monthly rent of a dwelling from the asking rent per m2 of its city, EUR; None without a positive rent and area."""
    if not rent_per_sqm or not area_sqm or rent_per_sqm <= 0 or area_sqm <= 0:
        return None
    return rent_per_sqm * area_sqm


def typical_dwelling_area(neighborhood_medians):
    """
    The unit's typical dwelling, m2: the mean over its neighborhoods of each neighborhood's median living area (so a
    neighborhood counts once, whatever its size, and a few very large dwellings do not move it). None without any.
    """
    values = [m for m in neighborhood_medians if m and m > 0]
    return sum(values) / len(values) if values else None


def unit_market_rent(rent_per_sqm_of_year, neighborhood_medians):
    """
    Monthly market rent of the unit's typical dwelling in the scenario year, EUR: the city's asking rent per m2 of that
    year (rent_at_year: the newest Pararius quarter moved with the rent index) x typical_dwelling_area.
    None without either.

    DAG edge: Property -> Rent
    """
    return market_rent(rent_per_sqm_of_year, typical_dwelling_area(neighborhood_medians))


RENT_BASE_YEAR = 2021       # first year of the Pararius series: the base year (= 100) of the rent index
RENT_CURVE_METHOD = ("city asking rent per m2 (annual mean of the quarters) rebased to 2021 = 100, carried on with the "
                     "national Pararius series, whose growth fades from the last-years trend to the series average, to 2100 (v1)")
RENT_PRICE_METHOD = "city asking rent per m2 x the dwelling's modelled price over the city's mean modelled price, x area (v1)"


def annual_rent_series(quarterly):
    """
    [(year, EUR/m2)] from [(year, quarter, EUR/m2)]: the mean of the quarters of each year. A year that is not
    complete (the latest one) is the mean of the quarters published so far, so it carries the season of those.
    """
    by_year = {}
    for year, _, value in quarterly:
        if value is not None:
            by_year.setdefault(year, []).append(value)
    return [(year, sum(values) / len(values)) for year, values in sorted(by_year.items())]


def rent_curve(city_series, national_series, long_run_pct=None, base_year=RENT_BASE_YEAR):
    """
    The rent index curve of a city, base year = 100: its own annual asking rent per m2 (annual_rent_series) rebased,
    carried beyond its last year with the year-on-year change of the national curve (the national series rebased,
    its growth fading from the recent trend to `long_run_pct`, default the average of the series), to
    HPI_END_YEAR. Same construction as the house price index (hpi_curve / hpi_local_curve); a trend continuation,
    not a forecast. Without a city series the national curve is returned; None without a base-year value.
    """
    national = hpi_curve(national_series, base_year=base_year, long_run_pct=long_run_pct) if national_series else None
    curve = None
    if city_series:
        curve = hpi_local_curve(city_series, national, base_year) if national else hpi_curve(city_series, base_year=base_year, long_run_pct=long_run_pct)
    curve = curve or national
    return {**curve, "method": RENT_CURVE_METHOD} if curve else None


def rent_year_factor(curve, year, last_observed_year):
    """
    Factor on the stored rents (the newest quarter) for the scenario `year`: the rent index of `year` over that of
    the last observed year. 1.0 without a curve or a value for either year.

        rent_year = rent_stored x I_year / I_last_observed_year
    """
    return hpi_price_factor(curve, year, last_observed_year)


def relative_rent_factor(modelled_price, city_mean_price):
    """
    Rent of a dwelling relative to the city's asking rent per m2: its modelled price per m2 (the active WOZ fit:
    accessibility, construction year, energy label, area shares, status) over the mean modelled price of the
    city's dwellings, so the city's mean factor is 1. 1.0 where either price is missing. The rent is assumed to
    move with the value like this (an assumption: the Pararius data has no variation inside a city to fit).
    """
    if not modelled_price or not city_mean_price or modelled_price <= 0 or city_mean_price <= 0:
        return 1.0
    return modelled_price / city_mean_price


def area_scaled_rent(mean_rent, area_sqm, mean_area_sqm):
    """
    Rent of a dwelling from the CBS mean rent of its group: the mean times the dwelling's area over the mean area of
    the group's dwellings, so the group's mean rent stays the CBS figure while a larger dwelling pays more. The mean
    rent unchanged where an area is missing. CBS publishes the rent per household, not per m2: this assumes the rent
    is proportional to the area within the group.
    """
    if not mean_rent or not area_sqm or not mean_area_sqm or area_sqm <= 0 or mean_area_sqm <= 0:
        return mean_rent
    return mean_rent * area_sqm / mean_area_sqm


# ASSUMPTION, not a measured value-to-rent link: the WOZ component of the regulated (WWS) rent points is capped at about
# a third of the total (Besluit huurprijzen woonruimte, WWS 2024). That caps a share of points; points also turn into rent
# in steps and rents are capped above a set level. 0.33 is therefore used as a damped elasticity of a corporation rent to
# the dwelling's value, a private (free-sector) rent follows it proportionally (1.0). Report results with other values
# (housing/tests/test_market_rent.py::RentValueTests checks the sensitivity); replace it by a measured link when found.
WWS_WOZ_SHARE = 0.33
RENT_VALUE_ELASTICITY = {PRIVATE: 1.0, CORPORATION: WWS_WOZ_SHARE}
RENT_VALUE_ELASTICITY_DEFAULT = 1.0   # all-tenant rent (landlord type unknown)


def rent_elasticity(landlord):
    """Elasticity of the rent to the dwelling's value for a landlord type (WWS-damped for corporations)."""
    return RENT_VALUE_ELASTICITY.get(landlord, RENT_VALUE_ELASTICITY_DEFAULT)


def value_factor(modelled_price, reference_price, elasticity=1.0):
    """
    Factor on a rent for the dwelling's value: (its modelled price per m2 / the reference price)^elasticity, 1.0
    where either price is missing (relative_rent_factor).
    """
    return relative_rent_factor(modelled_price, reference_price) ** elasticity


def dwelling_rent(basis_per_sqm, factor, area_sqm):
    """
    Monthly rent of a dwelling, EUR: basis per m2 x value factor x area; None without a positive basis and area.

        rent = b x (p / p_ref)^e x A

    DAG edge: Property -> Rent
    """
    if not basis_per_sqm or basis_per_sqm <= 0:
        return None
    return market_rent(basis_per_sqm * factor, area_sqm)


def group_rent_basis(mean_rent, factors_areas):
    """
    Rent per m2 that keeps the mean rent of a group of dwellings at `mean_rent` (the CBS figure) once each pays
    basis x factor x area: mean_rent / mean(factor x area) over the (factor, area) pairs with an area. None without
    a mean rent or any area. Generalises area_scaled_rent (factor 1 everywhere).
    """
    weights = [f * a for f, a in factors_areas if a and a > 0 and f and f > 0]
    if not mean_rent or not weights:
        return None
    return mean_rent / (sum(weights) / len(weights))


def rent_terms(monthly_rent, price):
    """(annual rent, price-to-rent ratio) of a rental; the ratio is 0 without a price or rent."""
    annual = monthly_rent * 12
    return annual, (price / annual if price and annual else 0)


def rented_count(n_dwellings, rental_pct, rng):
    """
    Number of the n dwellings of an area that are rented: n x share, the fraction rounded up with a
    probability equal to it (so the rounding does not bias the total over many areas). `rng` is a
    random.Random.
    """
    if not n_dwellings or rental_pct is None:
        return 0
    expected = n_dwellings * min(max(rental_pct, 0.0), 100.0) / 100.0
    whole = int(expected)
    return min(n_dwellings, whole + (1 if rng.random() < expected - whole else 0))


def draw_rented(pks, rental_pct, seed, key):
    """
    The rented dwellings among `pks` (sorted list): a seeded random sample of the size rented_count().
    `key` names the area (its PC6 code or neighborhood id), so each area has its own reproducible draw.
    """
    import random

    ordered = sorted(pks)
    rng = random.Random(f"{seed}:{key}")
    return sorted(rng.sample(ordered, rented_count(len(ordered), rental_pct, rng)))


def mean_equivalence_scale(one_person_pct, average_size):
    """
    CBS equivalence factor of the mean household of an area: one-person households (factor 1) at `one_person_pct`, the
    others a couple (ADULTS_MULTI) with the remaining persons as children, interpolated linearly between the
    CBS_EQUIVALENCE cells of the whole numbers of children. None without both inputs.
    """
    import math

    if one_person_pct is None or not average_size:
        return None
    p = min(max(one_person_pct, 0.0), 100.0) / 100.0
    if p >= 1.0:
        return 1.0
    multi_size = max(multi_person_size_from_mean(average_size, one_person_pct), float(ADULTS_MULTI))
    children = multi_size - ADULTS_MULTI
    low, high = math.floor(children), math.ceil(children)
    f_low, f_high = equivalence_scale(ADULTS_MULTI, low), equivalence_scale(ADULTS_MULTI, high)
    multi = f_low + (f_high - f_low) * (children - low)
    return p * 1.0 + (1.0 - p) * multi


def area_income(histories, weights, year):
    """
    (mean standardised income, projected) of a group of neighborhoods in `year`: income_at of each, weighted by
    `weights` ({neighborhood: households}; 1 when missing). `histories` is {neighborhood: (observed, trend)}
    (households.income_histories). (None, False) without any income.

    DAG edge: Income_Expenses -> Affordability_Stress (income of the scenario year)
    """
    total = weight_sum = 0.0
    projected = False
    for hood, (observed, trend) in histories.items():
        income, was_projected = income_at(observed, trend, year)
        if income is None:
            continue
        w = weights.get(hood) or 1.0
        total += income * w
        weight_sum += w
        projected = projected or was_projected
    if not weight_sum:
        return None, False
    return total / weight_sum, projected
