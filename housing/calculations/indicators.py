from django.db.models import Aggregate, Sum, Avg, F, FloatField, ExpressionWrapper, Count, Q
from django.db.models.functions import Coalesce


class Median(Aggregate):
    """PostgreSQL median (continuous 50th percentile) of a numeric column."""
    function = 'PERCENTILE_CONT'
    name = 'median'
    output_field = FloatField()
    template = '%(function)s(0.5) WITHIN GROUP (ORDER BY %(expressions)s)'

from ..models import (
    HousingSupplyDemand, HousingProject, CentralBankPolicy,
    CreditSupplyConditions, Mortgage, Rentals, HousePriceIndex,
    HousingAffordability, HouseholdSize, ResidentialProperty,
    NeighborhoodSocialProfile, WOZValue, MortgageRate, MarketRent,
)
from administrative.admin_units import cities_within, city_of, neighborhoods_within, province_of
from administrative.models import City, District, Neighborhood, Province
from builtup.models import Property, ZoningArea, Building
from physicalEnv.hilucs import hilucs_q
from . import affordability, chain, property_price


# -- Supply & Demand ---------------------------------------------------------

def calculate_supply_demand(city, year):
    """Housing supply vs demand for a city and year.

    DAG edges:  Total_Population -> Housing_Demand
                New_Units        -> Housing_Supply
                Housing_Demand   -> House_Price_Index
    """
    record = HousingSupplyDemand.objects.filter(city=city, year=year).first()
    if not record:
        return {
            'supply_units': 0,
            'demand_units': 0,
            'deficit': 0,
            'deficit_pct': None,
        }

    demand = record.demand_units or 0   # None until a household size is known
    deficit = demand - record.supply_units
    deficit_pct = round(deficit / demand * 100, 1) if demand else None
    return {
        'supply_units': record.supply_units,
        'demand_units': demand,
        'deficit': deficit,
        'deficit_pct': deficit_pct,
    }


def calculate_supply_demand_for_unit(adminBund, year):
    """Aggregate supply/demand across all cities within an admin unit."""
    cities = cities_within(adminBund)
    records = HousingSupplyDemand.objects.filter(city__in=cities, year=year)

    agg = records.aggregate(
        supply=Sum('supply_units'),
        demand=Sum('demand_units'),   # NULL demand (no household size yet) is ignored
    )
    supply = agg['supply'] or 0
    demand = agg['demand'] or 0
    deficit = demand - supply

    return {
        'supply_units': supply,
        'demand_units': demand,
        'deficit': deficit,
        'deficit_pct': round(deficit / demand * 100, 1) if demand else None,
        'supply_source': 'cbs',
    }


def supply_demand_from_dwellings(dwellings, population, average_size):
    """Supply/demand of a district or neighborhood, whose CBS stock is not imported.

    The CBS housing stock (HousingSupplyDemand) is per municipality, so below the
    city it would compare the whole city's homes with one neighborhood. There:
        supply = mapped dwellings (BAG woonfunctie, calculate_dwellings)
        demand = baseline population of the unit / persons per home (chain.demand_units)
    The dwelling count is today's BAG stock, whatever the year.

    DAG edges:  Total_Population, Household_Size -> Housing_Demand
    """
    demand = chain.demand_units(population, average_size) or 0
    deficit = demand - dwellings
    return {
        'supply_units': dwellings,
        'demand_units': demand,
        'deficit': deficit,
        'deficit_pct': round(deficit / demand * 100, 1) if demand else None,
        'supply_source': 'bag',
    }


# -- Household size & residents ----------------------------------------------

def calculate_household_size(adminBund, year):
    """Average persons per home of an admin unit (CBS), the dashboard slider's default.

    Each city contributes the household record of `year` (else the closest year,
    HouseholdSize.for_year); the unit's value is the sum of their populations over
    the sum of their households, so a big city weighs more than a small one.
    `year` of the result is the oldest year used; None values when no city has data.

    Below the municipality (a district or neighborhood) the value is that of its
    neighborhoods' CBS Wijken en Buurten mean household sizes, weighted by their
    households (chain.area_household_size), times the city's change of average
    size from its latest year to `year` (chain.residents_for_year), the same size
    its dwellings hold (Property.residents); the city's figure where no
    neighborhood has one.

    DAG edges:  Total_Population -> Household_Size, Household_Size -> Property
    """
    if isinstance(adminBund, (District, Neighborhood)):
        local = _neighborhood_household_size(adminBund, year)
        if local:
            return local
    records = [r for r in (HouseholdSize.for_year(c, year) for c in cities_within(adminBund))
               if r and r.population and r.households]
    population = sum(r.population for r in records)
    households = sum(r.households for r in records)
    # one-person households only when every city of the unit has them (a partial sum
    # would skew the persons per multi-person home)
    one_person = (sum(r.onePersonHouseholds for r in records)
                  if records and all(r.onePersonHouseholds is not None for r in records) else None)
    return {
        'average_size': round(population / households, 3) if households else None,
        'year': min((r.year for r in records), default=None),
        # True when some city has no record of `year` and the closest year stands in
        # (always so after the last CBS year: no household forecast is published)
        'carried': any(r.year != year for r in records),
        'households': households or None,
        'population': population or None,
        'one_person_households': one_person,
        'multi_person_size': chain.multi_person_size(population, households, one_person),
    }


def _neighborhood_household_size(adminBund, year):
    """calculate_household_size of a district or neighborhood from its neighborhoods' CBS figures; None without any."""
    from django.db.models import Max

    hoods = neighborhoods_within(adminBund)
    area = chain.area_household_size(hoods.values_list('households', 'avgHouseholdSize', 'onePersonHouseholds_pct'))
    if area is None:
        return None
    size, households, persons, one_person = area
    city = city_of(adminBund)
    record, latest = (HouseholdSize.for_year(city, year), HouseholdSize.latest(city.pk)) if city else (None, None)
    scaled = chain.residents_for_year(size, record.average_size if record else None,
                                      latest.average_size if latest else None)
    factor = scaled / size
    data_date = hoods.filter(avgHouseholdSize__isnull=False).aggregate(d=Max('populationDate'))['d']
    data_year = data_date.year if data_date else None
    return {
        'average_size': round(scaled, 3),
        'year': data_year,
        'carried': bool(record and record.year != year),
        'households': households,
        'population': round(persons * factor),
        'one_person_households': round(one_person) if one_person is not None else None,
        'multi_person_size': chain.multi_person_size(persons * factor, households, one_person),
        'source': 'Wijken en Buurten',
    }


# A population within this share of the whole-gemeente CBS figure counts as covering it.
POPULATION_COVERAGE_TOLERANCE = 0.98


def calculate_population_coverage(adminBund, population, year):
    """
    Whether the `population` shown for a city or province covers only the
    neighborhoods imported so far, and the CBS whole-gemeente population it falls
    short of.

    Without CBS forecast rows the shown population is City.currentPopulation, the
    sum of the imported neighborhoods; the stored demand never uses it (it takes
    the whole-gemeente CBS population, housing/calculations/chain.py::baseline_population),
    so only the panel's *inhabitants* line is short. Districts and neighborhoods
    are parts of a city by definition and get no note. Returns {'partial': False}
    when the figure is complete or no CBS population is known.

    Display only: it implements no edge of core/DAG.dot.
    """
    if not isinstance(adminBund, (City, Province)) or not population:
        return {'partial': False}
    cbs = 0
    for city in cities_within(adminBund):
        value, partial = chain.baseline_population(city, year)
        if value is None or partial:
            return {'partial': False}      # a city without a CBS figure: nothing to compare with
        cbs += value
    if not cbs or population >= cbs * POPULATION_COVERAGE_TOLERANCE:
        return {'partial': False}
    return {'partial': True, 'cbs_population': round(cbs), 'share_pct': round(population / cbs * 100)}


def calculate_loneliness(adminBund):
    """Mean share of severely lonely adults (%, RIVM) over the unit's neighborhoods.

    Only the fallback of calculate_living_alone; None when no neighborhood has a value.
    """
    mean = NeighborhoodSocialProfile.objects.filter(
        neighborhood__in=neighborhoods_within(adminBund),
        severeLoneliness_pct__isnull=False,
    ).aggregate(mean=Avg('severeLoneliness_pct'))['mean']
    return round(mean, 1) if mean is not None else None


def calculate_living_alone(adminBund):
    """
    Share of the residents who live alone (%) in the unit's neighborhoods, with its source.

    CBS Wijken en Buurten: one-person households = households x share of
    one-person households, each holding one person, over the inhabitants of the
    same neighborhoods (those with all three values). Without CBS values the RIVM
    severe-loneliness share stands in (a proxy: lonely people do not always live
    alone). {'pct': None, 'source': None} when neither exists.

    Dashboard what-if input only: no stored value depends on it, so it implements
    no edge of core/DAG.dot.
    """
    agg = neighborhoods_within(adminBund).filter(
        households__isnull=False, onePersonHouseholds_pct__isnull=False,
        currentPopulation__gt=0,
    ).aggregate(
        alone=Sum(ExpressionWrapper(F('households') * F('onePersonHouseholds_pct') / 100.0,
                                    output_field=FloatField())),
        residents=Sum('currentPopulation'),
    )
    share = chain.living_alone_share(agg['alone'], agg['residents'])
    if share is not None:
        return {'pct': round(share * 100, 1), 'source': 'cbs'}
    lonely = calculate_loneliness(adminBund)
    return {'pct': lonely, 'source': 'rivm' if lonely is not None else None}


def calculate_dwellings(adminBund, year=None):
    """Dwellings (BAG woonfunctie) of the unit, those that count as homes, and the residents estimated for them.

    The stored `Property.residents` (written by housing/signals.py) is the CBS mean
    household size of the dwelling's neighborhood, else the city's *latest* average
    persons per home. With a `year`, the estimate follows the dashboard: the stored
    residents of each city x that city's change of average size from its latest
    year to `year` (chain.residents_for_year; HouseholdSize.for_year takes the
    closest year where the year has none), so a 2019 view does not use the 2026
    size and the neighborhoods keep their pattern. Without a year, or for a city
    without a household size, the stored values are summed. A dwelling is
    usable when its building is not vacant and its area is at least
    chain.MIN_DWELLING_AREA_SQM; `usable_share` (1.0 without mapped dwellings) is
    what the supply of the unit is scaled by.

    DAG edges:  Household_Size -> Property
    """
    dwellings = ResidentialProperty.objects.filter(
        building__neighborhood__in=neighborhoods_within(adminBund))
    agg = dwellings.aggregate(
        count=Count('id'), residents=Sum('residents'),
        usable=Count('id', filter=Q(grossArea__gte=chain.MIN_DWELLING_AREA_SQM, building__vacant=False)),
    )
    count = agg['count'] or 0
    residents = agg['residents'] or 0
    if year is not None and count:
        per_city = dwellings.values('building__neighborhood__district__city_id').annotate(
            n=Count('id'), stored=Sum('residents'))
        residents = 0
        for row in per_city:
            city_id = row['building__neighborhood__district__city_id']
            record, latest = HouseholdSize.for_year(city_id, year), HouseholdSize.latest(city_id)
            residents += chain.residents_for_year(row['stored'] or 0, record.average_size if record else None,
                                                  latest.average_size if latest else None)
    return {
        'dwellings': count,
        'usable_dwellings': agg['usable'] or 0,
        'usable_share': (agg['usable'] or 0) / count if count else 1.0,
        'estimated_residents': round(residents) if residents else 0,
    }


# -- New Units (pipeline) ----------------------------------------------------

def calculate_new_units(city, year):
    """New housing units in the pipeline.

    DAG edges:  Zoning_Status -> New_Units
                Network       -> New_Units
                New_Units     -> Housing_Supply
                New_Units     -> Buildings
    """
    projects = HousingProject.objects.filter(
        neighborhood__district__city=city,
    )

    completed = projects.filter(year_expected_completion__lte=year)
    pipeline = projects.filter(year_expected_completion__gt=year)

    completed_agg = completed.aggregate(
        units=Sum('project_units'),
        count=Count('id'),
    )
    pipeline_agg = pipeline.aggregate(
        units=Sum('project_units'),
        count=Count('id'),
    )

    return {
        'completed_units': completed_agg['units'] or 0,
        'completed_projects': completed_agg['count'] or 0,
        'pipeline_units': pipeline_agg['units'] or 0,
        'pipeline_projects': pipeline_agg['count'] or 0,
    }


def calculate_new_units_for_unit(adminBund, year):
    """Aggregate new units across all cities within an admin unit."""
    neighborhoods = neighborhoods_within(adminBund)
    projects = HousingProject.objects.filter(neighborhood__in=neighborhoods)

    completed = projects.filter(year_expected_completion__lte=year)
    pipeline = projects.filter(year_expected_completion__gt=year)

    completed_agg = completed.aggregate(
        units=Sum('project_units'), count=Count('id'),
    )
    pipeline_agg = pipeline.aggregate(
        units=Sum('project_units'), count=Count('id'),
    )

    return {
        'completed_units': completed_agg['units'] or 0,
        'completed_projects': completed_agg['count'] or 0,
        'pipeline_units': pipeline_agg['units'] or 0,
        'pipeline_projects': pipeline_agg['count'] or 0,
    }


def calculate_pipeline_land_take(adminBund, year):
    """Land cover the housing pipeline would build on (dashboard only, writes nothing).

    The footprints of the unit's projects still to be completed after `year`
    (overlapping footprints counted once per city) are intersected with each
    city's latest land-cover year:

        A_k = area( (∪ project footprints) ∩ polygons of class k )

    Classes that already count as urban (physicalEnv URBAN_AREA_KEYWORDS:
    urban fabric, road, rail, transport) are infill; every other class is
    greenfield, i.e. land the New_Units would turn into urban fabric.
    `uncovered_ha` is footprint area outside any land-cover polygon.

    DAG edges:  New_Units -> Buildings -> LandCover (planned footprints)
    """
    from django.db import connection
    from administrative.models import District, Neighborhood
    from physicalEnv.models import LandCoverClasses, LandCoverVector
    from physicalEnv.signals import URBAN_AREA_KEYWORDS, _area_sql

    project_ids = list(
        HousingProject.objects.filter(
            neighborhood__in=neighborhoods_within(adminBund),
            year_expected_completion__gt=year,
        ).values_list('pk', flat=True)
    )
    result = {'by_class': [], 'footprint_ha': 0.0, 'greenfield_ha': 0.0,
              'infill_ha': 0.0, 'uncovered_ha': 0.0}
    if not project_ids:
        return result

    sql = f"""
        WITH p AS (
            SELECT d.city_id, ST_Union(hp.geom) AS geom
            FROM "{HousingProject._meta.db_table}" hp
            JOIN "{Neighborhood._meta.db_table}" n ON n.id = hp.neighborhood_id
            JOIN "{District._meta.db_table}" d ON d.id = n.district_id
            WHERE hp.id = ANY(%(ids)s)
            GROUP BY d.city_id
        ), latest AS (
            SELECT city_id, MAX(year) AS year
            FROM "{LandCoverVector._meta.db_table}"
            WHERE city_id IN (SELECT city_id FROM p)
            GROUP BY city_id
        )
        SELECT c.class_name, SUM({_area_sql("ST_Intersection(l.geom, p.geom)")}) AS area_m2
        FROM p
        JOIN latest ON latest.city_id = p.city_id
        JOIN "{LandCoverVector._meta.db_table}" l
             ON l.city_id = p.city_id AND l.year = latest.year
             AND l.geom && p.geom AND ST_Intersects(l.geom, p.geom)
        JOIN "{LandCoverClasses._meta.db_table}" c ON c.id = l.land_cover_type_id
        GROUP BY c.class_name
        UNION ALL
        SELECT NULL, SUM({_area_sql("p.geom")}) FROM p
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, {'ids': project_ids})
        rows = cursor.fetchall()

    footprint_m2 = next((area for name, area in rows if name is None), 0) or 0
    covered_m2 = 0.0
    for name, area_m2 in sorted((r for r in rows if r[0] is not None), key=lambda r: -(r[1] or 0)):
        area_m2 = area_m2 or 0.0
        covered_m2 += area_m2
        urban = any(kw in name.lower() for kw in URBAN_AREA_KEYWORDS)
        result['infill_ha' if urban else 'greenfield_ha'] += area_m2 / 1e4
        result['by_class'].append({'class_name': name, 'area_ha': round(area_m2 / 1e4, 2), 'urban': urban})

    result['footprint_ha'] = round(footprint_m2 / 1e4, 2)
    result['uncovered_ha'] = round(max(footprint_m2 - covered_m2, 0.0) / 1e4, 2)
    result['greenfield_ha'] = round(result['greenfield_ha'], 2)
    result['infill_ha'] = round(result['infill_ha'], 2)
    return result


# -- Mortgage -----------------------------------------------------------------

def calculate_mortgage_indicators(adminBund, year):
    """Mortgage indicators from central bank policy and credit conditions.

    DAG edges:  Central_Bank  -> Mortgage
                Credit_Supply -> Mortgage
                Mortgage      -> Affordability_Stress
                Mortgage      -> Income_Expenses
    """
    # Central bank policy / credit conditions are only recorded at
    # Province level, so a smaller adminBund resolves up to its province.
    province = province_of(adminBund)

    policy = CentralBankPolicy.objects.filter(
        province=province, year=year,
    ).first()

    credit = CreditSupplyConditions.objects.filter(
        province=province, year=year,
    ).first()

    # Aggregate actual mortgage data
    neighborhoods = neighborhoods_within(adminBund)
    buildings = Building.objects.filter(neighborhood__in=neighborhoods)
    properties = Property.objects.filter(building__in=buildings)
    mortgages = Mortgage.objects.filter(property__in=properties)

    agg = mortgages.aggregate(
        avg_monthly=Avg('monthlyPayment'),
        avg_interest=Avg('interestRate'),
        avg_loan=Avg('totalLoanAmount'),
        avg_term=Avg('loanTermYears'),
        total_count=Count('id'),
    )

    # The slider's starting value is the historical national rate of the year (DNB), else the province's
    # recorded credit-supply rate.
    historical, rate_year = affordability.mortgage_rate(year)
    if historical is not None:
        rate, rate_source = historical, f"DNB {rate_year}"
    else:
        rate, rate_source = (credit.mortgageRate, f"credit supply {year}") if credit else (None, None)

    return {
        'interest_rate': policy.interest_rate if policy else None,
        'ltv_limit': policy.LTV_limit if policy else None,
        'lti_limit': policy.LTI_limit if policy else None,
        'mortgage_rate': rate,
        'mortgage_rate_source': rate_source,
        'avg_term_years': round(agg['avg_term']) if agg['avg_term'] else None,
        'approval_rate': credit.mortgage_approval_rate if credit else None,
        'avg_down_payment_pct': credit.average_down_payment if credit else None,
        'avg_monthly_payment': round(agg['avg_monthly'], 2) if agg['avg_monthly'] else None,
        'avg_interest_rate': round(agg['avg_interest'], 2) if agg['avg_interest'] else None,
        'avg_loan_amount': round(agg['avg_loan'], 2) if agg['avg_loan'] else None,
        'total_mortgages': agg['total_count'] or 0,
    }


# -- Rent ---------------------------------------------------------------------

def calculate_rent_indicators(adminBund):
    """Rental market indicators.

    DAG edges:  Property -> Rent
                Rent     -> Income_Expenses
    """
    neighborhoods = neighborhoods_within(adminBund)
    buildings = Building.objects.filter(neighborhood__in=neighborhoods)
    properties = Property.objects.filter(building__in=buildings)
    rentals = Rentals.objects.filter(property__in=properties)

    agg = rentals.aggregate(
        avg_monthly=Avg('monthlyRent'),
        avg_annual=Avg('annualRent'),
        avg_price_to_rent=Avg('priceToRentRatio'),
        total_count=Count('id'),
    )

    return {
        'avg_monthly_rent': round(agg['avg_monthly'], 2) if agg['avg_monthly'] else None,
        'avg_annual_rent': round(agg['avg_annual'], 2) if agg['avg_annual'] else None,
        'avg_price_to_rent_ratio': round(agg['avg_price_to_rent'], 1) if agg['avg_price_to_rent'] else None,
        'total_rentals': agg['total_count'] or 0,
    }


def calculate_rent_history(adminBund):
    """
    Asking rent per m2 of the unit's city (Pararius, housing.MarketRent) for the Rental Market card: the quarterly
    values, the annual series, the national annual series and the rent index curve (2021 = 100, carried on with
    the national series; chain.rent_curve). Empty ({'curve': None}) for a unit with no city or a city without a
    series. Read-only; no DAG edge.
    """
    city = city_of(adminBund)
    rows = MarketRent.objects.filter(city=city) if city else MarketRent.objects.none()
    quarterly = [(r.year, r.quarter, r.rent_EUR_per_sqm) for r in rows.order_by('year', 'quarter')]
    national = [(r.year, r.quarter, r.rent_EUR_per_sqm)
                for r in MarketRent.objects.filter(region='National', city__isnull=True).order_by('year', 'quarter')]
    if not quarterly:
        return {'city': city, 'curve': None, 'quarterly': [], 'annual': [], 'national': []}
    annual, national_annual = chain.annual_rent_series(quarterly), chain.annual_rent_series(national)
    return {'city': city, 'quarterly': quarterly, 'annual': annual, 'national': national_annual,
            'latest': quarterly[-1], 'curve': chain.rent_curve(annual, national_annual)}


def rent_at_year(history, year):
    """
    The card's asking-rent values for the scenario `year`: {'rent_index', 'rent_yoy_change', 'rent_projected',
    'rent_per_sqm' (the newest quarter x the index of `year` over that of the last observed year), 'rent_quote'
    (label of the newest quarter), 'rent_base_year'}; None without a curve.
    """
    curve = (history or {}).get('curve')
    if not curve:
        return None
    latest_year, latest_quarter, latest_rent = history['latest']
    index, previous, projected = chain.hpi_at(curve, year)
    factor = chain.rent_year_factor(curve, year, curve['observed'][-1][0]) if year else 1.0
    yoy = round((index - previous) / previous * 100, 1) if index and previous else None
    return {'rent_index': round(index, 1) if index else None, 'rent_yoy_change': yoy, 'rent_projected': projected,
            'rent_per_sqm': round(latest_rent * factor, 2), 'rent_quote': f"Q{latest_quarter} {latest_year}",
            'rent_base_year': curve['base_year'], 'rent_city': history['city'].cityName if history.get('city') else None}


def rent_chart(history, year=None):
    """
    Chart geometry of the rent index curve (observed, then the extrapolation) in a window of chain.HPI_WINDOW_YEARS
    years centred on the scenario `year`, and its unit label; (None, '') without a curve.
    """
    from . import charts

    curve = (history or {}).get('curve')
    if not curve:
        return None, ''
    first, last = hpi_window(curve, year if year is not None else curve['observed'][-1][0])
    observed = [p for p in curve['observed'] if first <= p[0] <= last]
    projected = [p for p in curve['projected'] if first <= p[0] <= last]
    if projected and observed:
        projected = [observed[-1]] + projected
    return charts.line_chart([
        {"key": "index", "label": f"Observed (base year {curve['base_year']} = 100)", "points": observed},
        {"key": "projection", "label": "Trend extrapolation", "points": projected},
    ]), f"index ({curve['base_year']} = 100) · {first}-{last}"


# -- House Price Index --------------------------------------------------------

def calculate_house_price_index(adminBund, year):
    """National house price index of `year` as published (CBS 85773ENG, 2020 = 100) and its change on the
    previous year. The same for every area; the dashboard card shows the rebased curve (hpi_at_year).

    DAG edges:  Housing_Demand -> House_Price_Index
    """
    values = dict(HousePriceIndex.objects.filter(year__in=[year, year - 1]).values_list('year', 'index_value'))
    current, previous = values.get(year), values.get(year - 1)
    return {
        'avg_index': round(current, 1) if current else None,
        'yoy_change_pct': round((current - previous) / previous * 100, 1) if current and previous else None,
    }


def calculate_price_history(adminBund):
    """Yearly price series of a unit, for the House Price Index card's chart.

    * `woz`: CBS mean WOZ value per m2 (EUR/m2) weighted by the neighborhoods' dwellings, plotted at the
      CBS table year as published (every year available, none shifted): the unit's own price level;
    * `index`: the CBS national house price index (2020 = 100 as published), the same for every area;
    * `curve`: the unit's WOZ value rebased to chain.HPI_BASE_YEAR = 100 and carried to 2100 with the national
      index (build_curve).

    Each series is a list of (year, value) sorted by year. Read-only.
    """
    neighborhoods = neighborhoods_within(adminBund)
    index = list(HousePriceIndex.objects.order_by('year').values_list('year', 'index_value'))

    woz_rows = (WOZValue.objects.filter(neighborhood__in=neighborhoods, woz_per_sqm__isnull=False, dwellings__gt=0)
                .values('year').annotate(weighted=Sum(F('woz_per_sqm') * F('dwellings'), output_field=FloatField()),
                                         dwellings=Sum('dwellings')).order_by('year'))
    woz = [(r['year'], round(r['weighted'] / r['dwellings'], 1)) for r in woz_rows]
    history = {'woz': woz, 'index': index}
    history['curve'] = build_curve(history)
    return history


def build_curve(history, long_run_pct=None):
    """
    The House Price Index curve of a calculate_price_history result, base year = 100.

    The unit's own series is its CBS WOZ value per m2 (neighborhoods, dwelling-weighted); beyond its last year it
    moves with the national CBS index, whose growth fades from the last-10-years trend to `long_run_pct` (default:
    the average of the whole national series). Without WOZ values the national index itself is shown; without the
    national index the WOZ series continues with its own trend. None without a base-year value.
    """
    national = chain.hpi_curve(history['index'], long_run_pct=long_run_pct) if history['index'] else None
    if history['woz']:
        if national:
            local = chain.hpi_local_curve(history['woz'], national)
            if local:
                return local
        else:
            return chain.hpi_curve(history['woz'], long_run_pct=long_run_pct)
    return national


def hpi_at_year(curve, year):
    """
    The House Price Index card's value for `year` from the curve: {'avg_index', 'yoy_change_pct', 'projected',
    'base_year', 'growth_pct'}; None without a curve or outside it. Read-only, no DAG edge.
    """
    value, previous, projected = chain.hpi_at(curve, year)
    if value is None:
        return None
    yoy = round((value - previous) / previous * 100, 1) if previous else None
    return {'avg_index': round(value, 1), 'yoy_change_pct': yoy, 'projected': projected,
            'base_year': curve['base_year'], 'growth_pct': curve['growth_pct']}


def hpi_window(curve, year):
    """
    (first, last) year of the House Price Index chart: chain.HPI_WINDOW_YEARS wide and centred on the scenario
    `year` (moved inside the curve at its ends), so the chart follows the map's year.
    """
    first_year, last_year = curve['observed'][0][0], (curve['projected'] or curve['observed'])[-1][0]
    size = chain.HPI_WINDOW_YEARS
    first = min(max(year - size // 2, first_year), max(last_year - size + 1, first_year))
    return first, min(first + size - 1, last_year)


def price_chart(history, year=None, curve=None):
    """
    The chart of calculate_price_history: a window of chain.HPI_WINDOW_YEARS years of the index curve (observed, then
    the extrapolation to 2100) around the scenario `year`, from `curve` (the what-if long-run rate) or the stored one, when the series has a base-year
    value; else the WOZ value per m2, else the stored index.
    Returns (chart geometry or None, unit label).
    """
    from . import charts

    curve = curve or history.get('curve')
    if curve:
        first, last = hpi_window(curve, year if year is not None else curve['observed'][-1][0])
        observed = [p for p in curve['observed'] if first <= p[0] <= last]
        projected = [p for p in curve['projected'] if first <= p[0] <= last]
        if projected and observed:
            projected = [observed[-1]] + projected   # joined to the last observed year
        growth = (f" ({curve['recent_pct']:+.1f} % fading to {curve['long_run_pct']:+.1f} %/yr)"
                  if curve['recent_pct'] is not None else "")
        if curve.get('source') == 'area' and growth:
            growth = " with national growth" + growth
        return charts.line_chart([
            {"key": "index", "label": f"Observed (base year {curve['base_year']} = 100)", "points": observed},
            {"key": "projection", "label": f"Trend extrapolation{growth}", "points": projected},
        ]), f"index ({curve['base_year']} = 100) · {first}-{last}"
    if history['woz']:
        return charts.line_chart([{"key": "woz", "label": "WOZ value", "points": history['woz']}]), "EUR per m²"
    return charts.line_chart([{"key": "index", "label": "House price index", "points": history['index']}]), "index (base year = 100)"


# -- Property Market ----------------------------------------------------------

def calculate_property_indicators(adminBund):
    """Property market indicators.

    DAG edges:  Housing_Supply -> Property
                Zoning_Status  -> Property
                Property       -> Rent
                Property       -> House_Price_Index
                Property       -> Mortgage
    """
    neighborhoods = neighborhoods_within(adminBund)
    buildings = Building.objects.filter(neighborhood__in=neighborhoods)
    properties = Property.objects.filter(building__in=buildings)

    agg = properties.aggregate(
        avg_price=Avg('salePrice_EUR'),
        avg_listing=Avg('listingPrice_EUR'),
        avg_price_sqm=Avg('unitaryPrice_EUR_per_sqm'),
        avg_area=Avg('livingArea'),
        total_count=Count('id'),
    )
    # the median dwelling area of each neighborhood (one query): the typical dwelling of the Rental Market card. The area
    # is the living area, else the BAG usable area (the PDOK import stores the BAG oppervlakte in grossArea).
    neighborhood_median_areas = list(
        ResidentialProperty.objects.filter(building__in=buildings)
        .annotate(dwelling_area=Coalesce('livingArea', 'grossArea'))
        .filter(dwelling_area__gte=chain.MIN_DWELLING_AREA_SQM)
        .order_by().values('building__neighborhood')
        .annotate(median=Median('dwelling_area')).values_list('median', flat=True))

    # Vacancy from buildings
    vacancy = buildings.aggregate(
        total_units=Sum('numberUnits'),
        vacant_buildings=Count('id', filter=Q(vacant=True)),
        total_buildings=Count('id'),
    )

    avg_vacancy_rate = buildings.filter(
        vacancyRate__isnull=False,
    ).aggregate(avg=Avg('vacancyRate'))['avg']

    return {
        'avg_sale_price': round(agg['avg_price'], 2) if agg['avg_price'] else None,
        'avg_listing_price': round(agg['avg_listing'], 2) if agg['avg_listing'] else None,
        'avg_price_sqm': round(agg['avg_price_sqm'], 2) if agg['avg_price_sqm'] else None,
        'avg_living_area': round(agg['avg_area'], 1) if agg['avg_area'] else None,
        'neighborhood_median_areas': neighborhood_median_areas,
        'total_properties': agg['total_count'] or 0,
        'total_units': vacancy['total_units'] or 0,
        'vacant_buildings': vacancy['vacant_buildings'] or 0,
        'total_buildings': vacancy['total_buildings'] or 0,
        'avg_vacancy_rate': round(avg_vacancy_rate, 1) if avg_vacancy_rate else None,
    }


def calculate_modelled_price(adminBund):
    """
    Inputs of the modelled-price card: the mean stored modelled price of the unit's dwellings, the mean WOZ
    level of the same dwellings and the active fit (housing.PriceModel). The card itself is
    views._build_indicators (association-based scenario, upper bound, not a forecast).

    DAG edges:  Accessibility -> Property (with the stored prices per construction year the dashboard ages)
    """
    from administrative.models import Postcode4, Postcode6

    # a postcode area prices its own dwellings (by their BAG postcode), not the whole neighborhood around it
    prefix = adminBund.code if isinstance(adminBund, (Postcode4, Postcode6)) else None
    summary, model = property_price.unit_summary([n.pk for n in neighborhoods_within(adminBund)], postcode_prefix=prefix)
    return {'summary': summary, 'model': model}


# -- Zoning -------------------------------------------------------------------

# Dashboard zoning groups -> (HILUCS codes, codes carved out of them); a code
# includes everything below it in the hierarchy (see hilucs_q). 5.2
# "residential use with other compatible uses" is the mixed group.
ZONING_GROUPS = {
    'residential': (['5'], ['5.2']),
    'commercial': (['3.1', '3.2'], []),   # commercial; financial, professional and information services
    'industrial': (['2'], []),            # secondary production
    'mixed': (['5.2'], []),
}


def calculate_zoning(adminBund):
    """Zoning area breakdown.

    DAG edges:  Housing_Demand -> Zoning_Status
                Zoning_Status  -> Property
                Zoning_Status  -> New_Units
    """
    neighborhoods = neighborhoods_within(adminBund)
    zones = ZoningArea.objects.filter(neighborhood__in=neighborhoods)

    total_area = zones.aggregate(total=Sum('area'))['total'] or 0

    by_type = {}
    for zone_type, (codes, carved_out) in ZONING_GROUPS.items():
        group = zones.filter(hilucs_q('zone_type', codes))
        if carved_out:
            group = group.exclude(hilucs_q('zone_type', carved_out))
        type_agg = group.aggregate(
            area=Sum('area'),
            count=Count('id'),
            avg_benchmark=Avg('benchmarkPrice_per_sqm'),
        )
        by_type[zone_type] = {
            'area_sqm': type_agg['area'] or 0,
            'count': type_agg['count'] or 0,
            'area_pct': round((type_agg['area'] or 0) / total_area * 100, 1) if total_area else 0,
            'avg_benchmark_EUR_sqm': round(type_agg['avg_benchmark'], 2) if type_agg['avg_benchmark'] else None,
        }

    return {
        'total_area_sqm': total_area,
        'by_type': by_type,
    }


# -- Affordability ------------------------------------------------------------

def calculate_affordability(adminBund, year):
    """Housing affordability indicators.

    DAG edges:  Income_Expenses     -> Affordability_Stress
                Mortgage            -> Affordability_Stress
                Water_Tariff_Afford -> Income_Expenses
                Rent                -> Income_Expenses
                Mortgage            -> Income_Expenses
    """
    neighborhoods = neighborhoods_within(adminBund)
    records = HousingAffordability.objects.filter(
        neighborhood__in=neighborhoods, year=year,
    )

    if not records.exists():
        return {
            'avg_affordability_index': None,
            'avg_median_income': None,
            'avg_median_expenditure': None,
            'avg_median_disposable': None,
            'avg_median_house_price': None,
            'avg_median_rent': None,
            'avg_median_mortgage': None,
            'stress_distribution': {},
            'neighborhoods_reported': 0,
            'records': [],
        }

    agg = records.aggregate(
        avg_index=Avg('affordabilityIndex'),
        avg_income=Avg('medianIncome'),
        avg_expenditure=Avg('medianExpenditure'),
        avg_disposable=Avg('medianDisposableIncome'),
        avg_house_price=Avg('medianHousePrice'),
        avg_rent=Avg(Coalesce('rentUsed', 'medianRent')),
        avg_mortgage=Avg(Coalesce('mortgageUsed', 'medianMortgage')),
        avg_burden=Avg('housingCostBurden_pct'),
        avg_renter_burden=Avg('renterBurden_pct'),
        avg_owner_burden=Avg('ownerBurden_pct'),
        count=Count('id'),
    )

    # Stress level distribution
    stress_dist = {}
    for level_key, level_label in [('low', 'Low'), ('moderate', 'Moderate'), ('high', 'High')]:
        stress_dist[level_key] = records.filter(
            affordabilityStressLevel=level_key,
        ).count()

    return {
        'avg_affordability_index': round(agg['avg_index'], 2) if agg['avg_index'] else None,
        'avg_median_income': round(agg['avg_income'], 2) if agg['avg_income'] else None,
        'avg_median_expenditure': round(agg['avg_expenditure'], 2) if agg['avg_expenditure'] else None,
        'avg_median_disposable': round(agg['avg_disposable'], 2) if agg['avg_disposable'] else None,
        'avg_median_house_price': round(agg['avg_house_price'], 2) if agg['avg_house_price'] else None,
        'avg_median_rent': round(agg['avg_rent'], 2) if agg['avg_rent'] else None,
        'avg_median_mortgage': round(agg['avg_mortgage'], 2) if agg['avg_mortgage'] else None,
        'avg_burden_pct': round(agg['avg_burden'], 1) if agg['avg_burden'] else None,
        'avg_renter_burden_pct': round(agg['avg_renter_burden'], 1) if agg['avg_renter_burden'] else None,
        'avg_owner_burden_pct': round(agg['avg_owner_burden'], 1) if agg['avg_owner_burden'] else None,
        'stress_distribution': stress_dist,
        'neighborhoods_reported': agg['count'] or 0,
        'records': what_if_records(list(records)),
    }


def calculate_households(adminBund):
    """
    The households of the unit's dwellings and the inputs of their affordability stress ({'households', 'areas'},
    households.household_inputs): who is alone or a couple (housing.Household), the tenure and cost of each dwelling and the
    income history of its neighborhood. Empty lists without households or imported incomes. Read-only.

    DAG edges:  Household_Size      -> Property
                Income_Expenses     -> Affordability_Stress
    """
    from . import households

    ids = list(neighborhoods_within(adminBund).values_list('pk', flat=True))
    found, areas = households.household_inputs(ids) if ids else ([], {})
    return {'households': found, 'areas': areas}


def what_if_records(records):
    """
    The inputs of each affordability record the mortgage-rate slider needs to recompute its burden and stress level
    without writing (chain.what_if_affordability): income, the rent and mortgage the record used, the house price
    and the shares and factors of its burden. Records without a house price or a rate keep their stored payment.
    """
    from administrative.models import Neighborhood

    cities = dict(Neighborhood.objects.filter(pk__in=[r.neighborhood_id for r in records])
                  .values_list('pk', 'district__city_id'))
    profiles = {p.neighborhood_id: p for p in
                NeighborhoodSocialProfile.objects.filter(neighborhood_id__in=cities)}
    rows = []
    for record in records:
        profile = profiles.get(record.neighborhood_id)
        share = record.rentalShareUsed
        rows.append({
            'income': record.medianIncome * (record.equivalenceUsed or 1.0), 'rent': record.rentUsed, 'mortgage': record.mortgageUsed,
            'house_price': record.medianHousePrice, 'term': chain.MORTGAGE_DEFAULT_TERM_YEARS,
            'share': share, 'ses': profile.socioEconomicStatus if profile else None,
            'factors': affordability.tenure_factors(cities.get(record.neighborhood_id), record.year, share),
            'level': record.affordabilityStressLevel,
            'utilities': chain.monthly_utilities(record.waterCostUsed_EUR_yr, record.energyCostUsed_EUR_yr),
        })
    return rows
