"""
The population -> consumption -> demand -> supply security -> service time
chain of the water supply, written once and used by both paths:

* the stored path: ConsumptionCapita / TotalWaterDemand / SupplySecurity
  save() (re-run by watersupply/signals.py) with the *baseline* population of
  the record's year, i.e. the CBS median forecast without extra growth;
* the dashboard path: views._build_indicators with the population what-if of
  the request (forecast variant + extra growth from the population dock),
  which is never written to the database.

So the population slider is a deviation from the stored baseline computed by
the same equations, not a second implementation of them. Everything here is
pure except baseline_population(), the one function that reads the database.

DAG edges: Total_Population, ConsumptionCapita -> Total_Water_Demand
           Total_Water_Demand, Total_Water_Prod -> Supply_Security -> Service_Time
"""

SERVICE_HOURS_MAX = 24

# Total drinking-water demand = residential demand x this factor: small businesses
# (shops, offices, small trade on household-type connections) add 20 % to the
# residential use. Source: Vitens reports and calculations (core/data_sources.py, "Vitens small business").
SMALL_BUSINESS_DEMAND_FACTOR = 1.2


def baseline_population(city, year):
    """
    Population the stored chain uses for `city` in `year`: the CBS median
    forecast without extra growth (the population dock's default), falling
    back to the current population when no projection is imported. None when
    the city has neither, so callers can keep a stored value instead of
    writing zero.

    DAG edge: Population_Growth -> Total_Population
    """
    from administrative.calculations.population import get_population  # avoid import cycle at startup

    population = get_population(city, year)
    if not population and city.currentPopulation is None:
        return None
    return population


def residential_demand_m3_d(consumption_L_d, population):
    """Daily residential water demand in m3/day: L/person/day / 1000 * persons."""
    return consumption_L_d / 1000 * population


def demand_m3_d(consumption_L_d, population, small_business_factor=None):
    """
    Daily total water demand in m3/day: residential demand x the small business
    factor (default SMALL_BUSINESS_DEMAND_FACTOR, Vitens).

    DAG edges: Total_Population, ConsumptionCapita -> Total_Water_Demand
    """
    if small_business_factor is None:
        small_business_factor = SMALL_BUSINESS_DEMAND_FACTOR
    return residential_demand_m3_d(consumption_L_d, population) * small_business_factor


def watershed_population_share(unit_population, stored_population, population_served=None):
    """
    Share (0-1) of a watershed's extraction that goes to a unit:

        share = P_unit / max(P_stored, P_served)

    P_unit: the unit's neighborhoods in the watershed; P_stored: all stored
    neighborhoods in the watershed; P_served: Watershed.population_served, the
    residents the watershed actually supplies. Without P_served the stored
    neighborhoods would split all the water among themselves even when only one
    city of a regional supply area is imported. 0 when neither population is known.

    DAG edges: Available_FW -> Total_Extraction (watershed allocation)
    """
    denominator = max(stored_population or 0, population_served or 0)
    return (unit_population or 0) / denominator if denominator else 0.0


def consumption_m3_yr(consumption_L_d, population):
    """Yearly residential water consumption in m3/year (households only, no small business factor)."""
    return residential_demand_m3_d(consumption_L_d, population) * 365


def supply_security_pct(production_m3_d, demand):
    """Production as a percentage of demand (0 when there is no demand)."""
    return production_m3_d / demand * 100 if demand else 0


def service_time_hours(production_m3_d, demand):
    """
    Hours of supply per day: full service when production covers demand,
    otherwise the covered share of 24 h. Without demand, full service only if
    something is produced.
    """
    if not demand:
        return SERVICE_HOURS_MAX if production_m3_d > 0 else 0
    if production_m3_d >= demand:
        return SERVICE_HOURS_MAX
    return round(SERVICE_HOURS_MAX * production_m3_d / demand, 1)


DAYS_PER_YEAR = 365


def energy_cost_EUR_yr(kwh_day, price_EUR_kWh):
    """
    Yearly electricity cost of pumping: kWh/day x 365 x EUR/kWh.

    DAG edge: Energy_Consumption -> OPEX
    """
    return kwh_day * DAYS_PER_YEAR * price_EUR_kWh


def household_water_cost(consumption_L_d, household_size, tariff_EUR_m3):
    """
    (m3 a year, EUR a year) of a mean household: L/person/day x 365 / 1000 x persons x tariff. None without inputs.

    DAG edge: Water_Tariff_Afford -> Income_Expenses
    """
    if consumption_L_d is None or not household_size or tariff_EUR_m3 is None:
        return None
    m3 = consumption_L_d * DAYS_PER_YEAR / 1000.0 * household_size
    return m3, m3 * tariff_EUR_m3


WATER_AFFORDABILITY_THRESHOLD_PCT = 3.0
"""Fallback affordability threshold: the water bill should not exceed 3 % of household income (UNDP Human Development
Report 2006; the WHO/UN-Water guidance value). A MeteredResidential row carries its own threshold (userAffordability_PCT)."""


def water_burden_pct(bill_EUR_yr, income_EUR_yr):
    """
    Share of the income the water bill takes, in percent. None without a bill or a positive income.

    DAG edge: Water_Tariff_Afford -> CollectionRatio
    """
    if bill_EUR_yr is None or not income_EUR_yr or income_EUR_yr <= 0:
        return None
    return bill_EUR_yr / income_EUR_yr * 100.0


def affordable_share(burden_pct, threshold_pct=WATER_AFFORDABILITY_THRESHOLD_PCT):
    """
    Share of the billed households that can afford the tariff, 0..1: all of them while the burden stays within the
    threshold, else threshold / burden (a mean burden twice the threshold leaves half of the bills payable; the
    rest is not collected). None without a burden: the stored collection stays as it is.

    DAG edge: Water_Tariff_Afford -> CollectionRatio
    """
    if burden_pct is None or threshold_pct is None or threshold_pct <= 0:
        return None
    if burden_pct <= threshold_pct:
        return 1.0
    return threshold_pct / burden_pct


def effective_collection_ratio(collected_meters, installed_meters, share=None):
    """
    Collected / installed meters, 0..1, scaled by the affordable share (1 when unknown): the meters whose
    households cannot afford the tariff are not collected, so their revenue is lost against the OPEX. At most 1.

    DAG edges: Metered_Res_Water -> CollectionRatio, Water_Tariff_Afford -> CollectionRatio
    """
    if not installed_meters:
        return 0.0
    return min(1.0, collected_meters / installed_meters) * (1.0 if share is None else share)


def metered_revenue_EUR_yr(consumption_L_d, population_served, tariff_EUR_m3, collection_ratio):
    """
    Yearly revenue of a metered area: L/person/day x 365 / 1000 x people served x tariff x effective collection
    ratio (the billed and affordable share). None without the consumption, people or tariff.

    DAG edges: Water_Tariff_Afford -> CollectionRatio, CollectionRatio -> OPEX_Recovery
    """
    if consumption_L_d is None or not population_served or tariff_EUR_m3 is None:
        return None
    return consumption_L_d * DAYS_PER_YEAR / 1000.0 * population_served * tariff_EUR_m3 * collection_ratio


# ── Water quality -> user acceptance -> collection (what-if game) ──────
# There is no data linking quality to willingness to pay: all four constants are MODELLING ASSUMPTIONS for
# exploring scenarios, not measurements or published values.
DEFAULT_TREATMENT_EFFICIENCY_PCT = 98.0   # baseline when the year has no WaterTreatment record
DEFAULT_WQ_COMPLIANCE_PCT = 99.9          # baseline compliance when the year has no samples
WQ_ACCEPTANCE_TARGET_PCT = 99.0           # at or above this compliance every user accepts the water
DEFAULT_WQ_SENSITIVITY = 5.0              # % of users lost per percentage point of compliance below the target


def compliance_pct_at_efficiency(base_compliance_pct, base_efficiency_pct, efficiency_pct):
    """
    Samples meeting the standards (%) if treatment ran at `efficiency_pct`: the baseline compliance scaled by
    efficiency / baseline efficiency, at most 100. Unchanged at the baseline efficiency or without one.

    DAG edge: WT_Efficiency -> Samples_WQ
    """
    if not base_efficiency_pct or efficiency_pct is None:
        return base_compliance_pct
    return min(100.0, base_compliance_pct * efficiency_pct / base_efficiency_pct)


def user_acceptance_share(compliance_pct, sensitivity=DEFAULT_WQ_SENSITIVITY):
    """
    Share of users (0..1) who accept the water: 1 at or above WQ_ACCEPTANCE_TARGET_PCT, then `sensitivity` percent
    of the users less per percentage point of compliance below it, at least 0.

    DAG edge: Samples_WQ -> User_Acceptance_WS
    """
    shortfall = max(0.0, WQ_ACCEPTANCE_TARGET_PCT - compliance_pct)
    return max(0.0, 1.0 - sensitivity * shortfall / 100.0)


def acceptance_collection_factor(acceptance, base_acceptance):
    """
    Multiplier of the observed collection ratio: the observed payments already reflect today's acceptance, so only
    the change counts (1 at the baseline). Users who reject the water do not pay.

    DAG edge: User_Acceptance_WS -> CollectionRatio
    """
    return acceptance / base_acceptance if base_acceptance else 1.0


HOURS_PER_DAY = 24
SECONDS_PER_HOUR = 3600


def well_capacity_Mm3_yr(pump_max_flow_m3_s):
    """
    Physical yearly capacity of a well station in Mm3/year: its maximum pump
    flow running all day, all year (m3/s x 3600 x 24 x 365 / 1e6). None without
    a maximum flow. The operation time is the current schedule, not a limit.

    DAG edge: Total_Water_Demand -> Total_Extraction (capacity limit)
    """
    if not pump_max_flow_m3_s or pump_max_flow_m3_s <= 0:
        return None
    return pump_max_flow_m3_s * SECONDS_PER_HOUR * HOURS_PER_DAY * DAYS_PER_YEAR / 1e6


def effective_operation_hours(volume_Mm3_yr, pump_flow_m3_s, scheduled_hours):
    """
    Hours a pump runs per day to deliver `volume_Mm3_yr`: V / (Q x 3600) / 365,
    at most 24 h. A well asked for a (demand-driven) volume runs that long, so
    its pump energy, cost and emissions follow the volume; without a volume or
    a pump flow the scheduled hours stay.

    DAG edge: Total_Water_Demand -> Total_Extraction -> Energy_Consumption
    """
    if volume_Mm3_yr is None or not pump_flow_m3_s or pump_flow_m3_s <= 0:
        return scheduled_hours
    hours = volume_Mm3_yr * 1e6 / DAYS_PER_YEAR / (pump_flow_m3_s * SECONDS_PER_HOUR)
    return min(float(HOURS_PER_DAY), hours)


def extraction_limit_Mm3_yr(permit_Mm3_yr, capacity_Mm3_yr):
    """
    Most a well can extract in a year: the lower of its legal extraction permit
    and its pump capacity. None when neither is known (an unlimited well is not
    allocated to).

    DAG edge: Total_Water_Demand -> Total_Extraction (permit and capacity limits)
    """
    limits = [v for v in (permit_Mm3_yr, capacity_Mm3_yr) if v is not None]
    return max(min(limits), 0.0) if limits else None


def allocate_extraction_Mm3_yr(required_Mm3_yr, limits_Mm3_yr):
    """
    Share the extraction the demand asks for over wells, in proportion to their
    limits (so each gets the same fraction of its limit and none passes it):

        x_i = L_i x min(1, R / sum(L))

    required_Mm3_yr: R, demand not covered by imports and by wells without a limit;
    limits_Mm3_yr: {well id: L_i} (limits from extraction_limit_Mm3_yr).
    Returns {well id: x_i}; all wells at their limit when R exceeds sum(L), i.e.
    the demand is then not met (shown by Supply_Security).

    DAG edge: Total_Water_Demand -> Total_Extraction
    """
    total = sum(limits_Mm3_yr.values())
    if not total:
        return {k: 0.0 for k in limits_Mm3_yr}
    fraction = min(1.0, max(required_Mm3_yr, 0.0) / total)
    return {k: limit * fraction for k, limit in limits_Mm3_yr.items()}


# CAPEX of a m3 from a well (annualised investment / yearly volume), EUR/m3, by year; used for a well
# without its own capex_EUR_m3. The value of a year holds for the later years until a newer one is given.
# Source: supplied by the project owner for 2025 (no published reference yet: cite it in core/data_sources.py).
DEFAULT_CAPEX_EUR_M3 = {2025: 0.140}


def default_capex_EUR_m3(year):
    """Default CAPEX in EUR/m3 for `year`: the latest listed year not after it; None before the first."""
    years = [y for y in DEFAULT_CAPEX_EUR_M3 if year is not None and y <= year]
    return DEFAULT_CAPEX_EUR_M3[max(years)] if years else None


# Dutch drinking water sector, reference year 2024. Source: Vewin, Kerngegevens drinkwater 2025
# (core/data_sources.py, "Vewin Kerngegevens drinkwater 2025"); the non-revenue water is provisional there.
NL_MAINS_KM = 121_565
NL_CONNECTIONS = 8_691_000
NL_PRODUCTION_Mm3 = 1_160
NL_NON_REVENUE_Mm3 = 75
NL_MAINS_M_PER_CONNECTION = NL_MAINS_KM * 1000 / NL_CONNECTIONS   # 13.99 m, the national mean (comparison)
NL_NON_REVENUE_SHARE = NL_NON_REVENUE_Mm3 / NL_PRODUCTION_Mm3     # 6.5 %, the national mean (comparison)

# Vitens, 2024: the company whose tariffs PUBLISHED_WATER_TARIFF holds, so the model is calibrated with its own
# network. Mains and connections: Vewin Kerngegevens 2025 (supply area table: 48 339 km, 2 787 thousand connections;
# Vitens' annual report says 48 000 km and 2 786 thousand customers). Non-revenue water (NIRG): Vitens, Jaarverslag 2024,
# 6.8 % of the water delivered to the network (25.0 of 368.4 Mm3). core/data_sources.py, "Vitens Jaarverslag 2024".
VITENS_MAINS_KM = 48_339
VITENS_CONNECTIONS = 2_787_000
MAINS_M_PER_CONNECTION = VITENS_MAINS_KM * 1000 / VITENS_CONNECTIONS   # 17.35 m
NON_REVENUE_SHARE = 0.068   # a m3 sold needs 1 / (1 - 0.068) m3 into the network

# Published residential tariff of Vitens, incl. VAT, standard connection (<= 2.5 m3/h).
# Source: Vitens consumer tariffs 2026 and 2027 (core/data_sources.py, "Published drinking water tariff 2026-2027").
# bol_EUR_m3 is the Tap Water Tax (Belasting op Leidingwater), a tax and not a cost of the company; None = not yet known.
VAT_RATE = 0.09
PUBLISHED_WATER_TARIFF = {
    2026: {'volumetric_EUR_m3': 1.34, 'capacity_EUR_yr': 56.68, 'bol_EUR_m3': 0.477, 'no_meter_EUR_yr': 204.16},
    2027: {'volumetric_EUR_m3': 1.38, 'capacity_EUR_yr': 58.53, 'bol_EUR_m3': None, 'no_meter_EUR_yr': 210.81},
}


def published_tariff(year):
    """The published tariff of `year`, or of the latest listed year before it; None before the first (2026)."""
    years = [y for y in PUBLISHED_WATER_TARIFF if year is not None and y <= year]
    return PUBLISHED_WATER_TARIFF[max(years)] if years else None


def published_tariff_year(year):
    """The listed tariff year nearest to `year` (the latest before it, else the earliest): the year to price from."""
    if year is None:
        return None
    earlier = [y for y in PUBLISHED_WATER_TARIFF if y <= year]
    return max(earlier) if earlier else min(PUBLISHED_WATER_TARIFF)


def published_bill_EUR_yr(consumption_m3_yr, connections, tariff_year):
    """
    Yearly bill at the published tariff of `connections` homes using `consumption_m3_yr` together, EUR in the prices
    of `tariff_year`: (what the households pay, incl. VAT and Tap Water Tax; what the company keeps, excl. both).
    An unknown tax rate (2027) adds none. None without a published tariff or consumption.

    DAG edges: Water_Tariff_Afford -> CollectionRatio, CollectionRatio -> OPEX_Recovery
    """
    tariff = published_tariff(tariff_year)
    if tariff is None or consumption_m3_yr is None:
        return None
    charged = tariff['volumetric_EUR_m3'] * consumption_m3_yr + tariff['capacity_EUR_yr'] * connections
    return charged + (tariff['bol_EUR_m3'] or 0.0) * consumption_m3_yr, charged / (1 + VAT_RATE)


def estimate_mains_km(connections, m_per_connection=MAINS_M_PER_CONNECTION):
    """
    Length of the distribution mains in km when no pipe geometry is stored: connections x metres of mains per
    connection (Vitens' 17.4 m, the company of the tariffs; the national mean is 14.0 m). A placeholder for areas without PipeNetwork rows; a dense
    city has less per connection and a rural area more. None without connections.

    DAG edge: CityArea -> Network
    """
    if connections is None or connections < 0:
        return None
    return connections * m_per_connection / 1000


def mains_km(stored_km, connections, new_km=0.0):
    """
    Mains length used by the cost model, km: the stored PipeNetwork length when there is one (> 0), else the
    estimate from the connections, plus the km of new pipes planned (not yet in the database).
    None when neither a stored length nor connections are known.

    DAG edge: CityArea -> Network
    """
    base = stored_km if stored_km else estimate_mains_km(connections)
    return None if base is None else base + (new_km or 0.0)


def capacity_cost_per_km_EUR_yr(year):
    """
    Cost the fixed charge recovers per km of mains in a year, EUR/km/yr, excl. VAT: the capacity charge x the
    connections / the mains of Vitens (2024). The ACM puts connection, sales and the capacity part of
    distribution on the capacity tariff carrier, so this is the Vitens-average top-down cost of keeping a km of
    network and its customers connected, not an engineering unit cost. None before the first published tariff.

    DAG edge: Network -> OPEX
    """
    tariff = published_tariff(year)
    if tariff is None:
        return None
    return tariff['capacity_EUR_yr'] / (1 + VAT_RATE) * VITENS_CONNECTIONS / VITENS_MAINS_KM


def capacity_charge_EUR_yr(mains_km_value, connections, year):
    """
    Fixed charge per connection, EUR/yr excl. VAT, when the network is `mains_km_value` long and serves
    `connections`: km x capacity_cost_per_km / connections. With the national mains per connection it equals
    the published charge; new pipes without new connections raise it. None without a network, connections or tariff.

    DAG edge: Network -> OPEX
    """
    per_km = capacity_cost_per_km_EUR_yr(year)
    if per_km is None or mains_km_value is None or not connections or connections <= 0:
        return None
    return mains_km_value * per_km / connections


def retail_tariff_breakdown(production_EUR_m3, consumption_m3_yr, year, reference_production_EUR_m3=None,
                            capacity_EUR_yr=None):
    """
    Top-down retail bill of a connection in `year`, EUR/yr, split in the cost layers of the published tariff
    (ACM two-step structure, core/data_sources.py). The published volumetric tariff (excl. VAT) is the target:
    the model's well cost, grossed up for the non-revenue water (a m3 sold needs 1 / (1 - NRW) m3 produced), is
    its production layer, and what is left is distribution, treatment-network, sales and financing cost that
    varies with the volume. The capacity charge covers connection, sales and the capacity part of distribution.
    VAT is on top of both; the Tap Water Tax (BoL) is a tax on the volume, with its rate unknown for 2027 (not
    added then, `bol_known` False).

    The distribution layer (`variable_other`) is a RESIDUAL calibrated to the published tariff, not a measured or
    independently sourced cost: Vewin and the ACM publish no split per process. An independent check needs a
    water company's cost price model (kostprijsmodel), which each company submits to the ACM.

    Pass-through: with `reference_production_EUR_m3` (the well cost at which the published tariff holds, in the
    prices of the tariff year) the residual is fixed at v - p'_ref, so the volumetric rate is p' + (v - p'_ref):
    a well cost above (below) the reference raises (lowers) the bill by the grossed-up difference per m3, and the
    bill equals the published tariff at the reference. Without it the bill is the published tariff whatever the
    well cost (it only sets the split). `capacity_EUR_yr` (excl. VAT, e.g. capacity_charge_EUR_yr of the unit's
    network) replaces the published fixed charge.

    `production_EUR_m3` None (no well cost yet) leaves the production layer and the remainder undivided: the
    whole volumetric tariff is returned as `variable_other`. A production cost above the published tariff
    gives a remainder of 0 (the model then costs more than the company charges: check the inputs).
    None without a published tariff or consumption.

    DAG edges: OPEX -> Water_Tariff_Afford, Network -> OPEX
    """
    tariff = published_tariff(year)
    if tariff is None or consumption_m3_yr is None or consumption_m3_yr < 0:
        return None
    volumetric = tariff['volumetric_EUR_m3'] / (1 + VAT_RATE)
    production = None if production_EUR_m3 is None else production_EUR_m3 / (1 - NON_REVENUE_SHARE)
    if production is not None and reference_production_EUR_m3 is not None:
        other = max(volumetric - reference_production_EUR_m3 / (1 - NON_REVENUE_SHARE), 0.0)   # the residual, fixed
        production_EUR = production * consumption_m3_yr
    else:
        other = volumetric if production is None else max(volumetric - production, 0.0)
        production_EUR = 0.0 if production is None else min(production, volumetric) * consumption_m3_yr
    variable_other_EUR = other * consumption_m3_yr
    capacity_EUR = tariff['capacity_EUR_yr'] / (1 + VAT_RATE) if capacity_EUR_yr is None else capacity_EUR_yr
    vat_EUR = VAT_RATE * (production_EUR + variable_other_EUR + capacity_EUR)
    bol_known = tariff['bol_EUR_m3'] is not None
    bol_EUR = tariff['bol_EUR_m3'] * consumption_m3_yr if bol_known else 0.0
    total = production_EUR + variable_other_EUR + capacity_EUR + vat_EUR + bol_EUR
    return {
        'year': year, 'consumption_m3_yr': consumption_m3_yr,
        'production_EUR_yr': production_EUR, 'variable_other_EUR_yr': variable_other_EUR,
        'capacity_EUR_yr': capacity_EUR, 'vat_EUR_yr': vat_EUR, 'bol_EUR_yr': bol_EUR, 'bol_known': bol_known,
        'total_EUR_yr': total,
        'effective_EUR_m3': total / consumption_m3_yr if consumption_m3_yr else None,
    }


def well_cost_EUR_m3(labor, energy, chemicals, tax, co2, drought_damage, capex):
    """
    Full cost of a m3 from a well, EUR/m3: labor + energy + chemicals + tax
    (the OPEX parts) + CO2 + drought damage (environmental) + CAPEX. The four
    OPEX parts must all be known, else None: a tariff without them would be
    only the optional parts. CO2, drought damage and CAPEX count as 0 when missing.

    DAG edge: OPEX -> Water_Tariff_Afford
    """
    if any(p is None for p in (labor, energy, chemicals, tax)):
        return None
    return sum(p or 0.0 for p in (labor, energy, chemicals, tax, co2, drought_damage, capex))


def pump_energy_EUR_m3(rate_kWh_h, hours_per_day, volume_m3_d, price_EUR_kWh):
    """
    Energy cost of a m3 pumped: rate [kWh/h] x hours/day x price [EUR/kWh] /
    volume [m3/day]. None without the rate, the hours, a positive volume or the
    price (the caller then uses the stored energy share).

    DAG edge: OPEX -> Water_Tariff_Afford
    """
    if rate_kWh_h is None or hours_per_day is None or not volume_m3_d or volume_m3_d <= 0 or price_EUR_kWh is None:
        return None
    return rate_kWh_h * hours_per_day * price_EUR_kWh / volume_m3_d


def volume_weighted_mean(rows):
    """
    Mean of value over (value, weight) rows weighted by the weights: the tariff
    that recovers the cost of all the wells' water. None without a positive
    total weight.

    DAG edge: OPEX -> Water_Tariff_Afford
    """
    rows = [(v, w) for v, w in rows if v is not None and w and w > 0]
    total = sum(w for _, w in rows)
    return sum(v * w for v, w in rows) / total if total else None


def cost_per_user_EUR_yr(total_cost_EUR, users):
    """
    Yearly water supply cost carried by each user: the overall cost divided
    evenly over the total number of users (EUR/year / users = EUR/user/year).
    None without a cost or without users, so callers keep the stored value.

    DAG edge: NumberUsers -> Water_Tariff_Afford
    """
    if total_cost_EUR is None or not users or users <= 0:
        return None
    return total_cost_EUR / users


def share_pct(part, total):
    """part / total in percent, one decimal (0 without a total)."""
    return round(part / total * 100, 1) if total else 0


def coverage_pct(served, total):
    """
    Share of the water users inside the network's service area, in percent
    (0 without users). DAG edge: NumberUsers -> Coverage_WS
    """
    return round(served / total * 100, 1) if total else 0


def recharge_Mm3_yr(infiltration_depth_cm_yr, area_m2):
    """
    Yearly recharge of a fresh-water source in Mm3/year: the depth of water
    that infiltrates in a year over the source's area.
        V = depth [cm/yr] / 100 * area [m2] / 1e6
    The infiltration *rate* (cm/h) is a capacity during rain, not a yearly
    amount, so it does not enter here.

    DAG edge: Infiltration -> Available_FW
    """
    return infiltration_depth_cm_yr / 100 * area_m2 / 1e6


def recharge_depth_cm_yr(daily_rain_mm, et_ref_mm_yr, composition):
    """
    Yearly recharge depth (cm/yr) of an area from a year of daily rain, a
    year's reference evapotranspiration and its soil-group x land-cover
    composition, as a simple yearly water balance:

        runoff_d = sum over pieces of SCS Q(P_d, CN_piece) x area_piece / area
        recharge = max(0, sum(P_d) - sum(runoff_d) - ET_ref) / 10

    Q is computed per piece and day (physicalEnv.calculations.soil.scs_runoff_mm), because
    it is non-linear in both P and CN. Simplifications: Makkink reference ET
    with crop factor 1 for every surface, no soil-moisture store between days
    (a dry year gives 0, not a deficit carried over), and pieces without a
    curve number are left out of the area.

    composition: [(soil_group, land_cover_class, area_m2), ...]
    Returns None when no piece has a curve number.

    DAG edges:  Meteorology  -> Available_FW
                LandCover    -> Infiltration -> Available_FW
                Soil_Type    -> Infiltration -> Available_FW
    """
    balance = yearly_water_balance_mm(daily_rain_mm, et_ref_mm_yr, composition)
    return None if balance is None else balance['recharge_mm'] / 10


def yearly_water_balance_mm(daily_rain_mm, et_ref_mm_yr, composition):
    """
    The yearly water balance behind recharge_depth_cm_yr, in mm over the
    area: {'rain_mm', 'runoff_mm', 'et_mm', 'recharge_mm'}, where

        recharge = max(0, rain - runoff - ET_ref)
        et       = the part of ET_ref the rain left after runoff
                   (min(ET_ref, rain - runoff)), so rain = runoff + et + recharge

    None when no piece has a curve number. See recharge_depth_cm_yr for the
    method and its simplifications.

    DAG edges:  Meteorology  -> Available_FW
                LandCover    -> Infiltration -> Available_FW
                Soil_Type    -> Infiltration -> Available_FW
    """
    from physicalEnv.calculations.soil import curve_number, scs_runoff_mm

    # Pieces with the same curve number behave alike: weight per CN.
    area_by_cn = {}
    for soil_group, land_cover_class, area_m2 in composition:
        cn = curve_number(land_cover_class, soil_group)
        if cn is None or area_m2 <= 0:
            continue
        area_by_cn[cn] = area_by_cn.get(cn, 0.0) + area_m2
    total = sum(area_by_cn.values())
    if not total:
        return None
    shares = [(cn, a / total) for cn, a in area_by_cn.items()]
    rain = runoff = 0.0
    for p in daily_rain_mm:
        if not p or p <= 0:
            continue
        rain += p
        runoff += sum(scs_runoff_mm(p, cn) * share for cn, share in shares)
    et_ref = et_ref_mm_yr or 0.0
    return {
        'rain_mm':     rain,
        'runoff_mm':   runoff,
        'et_mm':       min(et_ref, rain - runoff),
        'recharge_mm': max(0.0, rain - runoff - et_ref),
    }


def scenario_water_balance(balance, composition, climate_key):
    """
    yearly_water_balance_mm of a station year (`balance` from
    weather.calculations.water_balance.yearly_water_balance) moved into a
    KNMI'23 scenario by delta-change: each day's rain x (1 + its season's
    precipitation change), the year's Makkink ET x (1 + the yearly change)
    (weather/calculations/climate.py). The current climate gives the observed
    balance. Used by the water dashboard's recharge card and the stored
    watersupply.ScenarioFreshWater. None without a balance or curve numbers.

    DAG edges:  Climate_Change -> Meteorology -> Available_FW
    """
    from weather.calculations import climate

    if not balance:
        return None
    # The station year already holds part of the change (climate.observed_offset).
    year = balance.get('year')
    return yearly_water_balance_mm(
        climate.apply_to_daily_rain(balance['daily_rain_mm'], balance.get('daily_months'), climate_key, year),
        climate.apply_to_et(balance['et_ref_mm'], climate_key, year),
        composition)


# ── Unavoidable Annual Real Losses and the Infrastructure Leakage Index ──
#
# UARL [L/day] = (18 Lm + 0.8 Nc + 25 Lp) x P   (Lambert et al. 1999, IWA Water
# Loss Task Force; Lm = mains km, Nc = service connections, Lp = km of private
# pipe from the property boundary to the meter, P = average pressure in m).
UARL_MAINS_L_KM_M = 18.0        # L / km of mains / day / m of pressure
UARL_CONNECTION_L_M = 0.8       # L / service connection / day / m of pressure
UARL_PRIVATE_L_KM_M = 25.0      # L / km of private pipe / day / m of pressure
L_PER_M3 = 1000.0

# The equation holds for larger systems only (Lambert & McKenzie 2002,
# "Practical experience in using the Infrastructure Leakage Index"):
UARL_MIN_CONNECTIONS = 3000     # service connections
UARL_MIN_DENSITY_CONN_KM = 20   # connections per km of mains
UARL_MIN_PRESSURE_M = 25        # m

# No measured pressure or private-pipe data is imported yet. The pressure is an
# editable value per city and year (CoverageWaterSupply.avg_pressure_m) that
# starts at DEFAULT_PRESSURE_M: just above the equation's validity floor and
# within Dutch distribution pressures (2.5-3.5 bar). The private pipe length
# per connection is editable on each LeakageIndex row: 5 m is the typical
# front-garden length to a meter in the meterkast of a Dutch dwelling.
DEFAULT_PRESSURE_M = 30.0
DEFAULT_PRIVATE_PIPE_M = 5.0


def uarl_m3_d(mains_km, connections, private_pipe_km, pressure_m):
    """
    Unavoidable Annual Real Losses in m³/day (IWA, Lambert et al. 1999):
    (18 Lm + 0.8 Nc + 25 Lp) x P / 1000.

    DAG edge: Network -> ILI
    """
    litres = (UARL_MAINS_L_KM_M * mains_km
              + UARL_CONNECTION_L_M * connections
              + UARL_PRIVATE_L_KM_M * private_pipe_km) * pressure_m
    return litres / L_PER_M3


def ili(carl_m3_d, uarl_m3_d):
    """
    Infrastructure Leakage Index = CARL / UARL (two decimals; None without UARL).
    Real losses only: apparent losses are no leakage and do not enter it.

    DAG edges: Real_Losses -> ILI, Network -> ILI
    """
    if not uarl_m3_d or uarl_m3_d <= 0 or carl_m3_d is None:
        return None
    return round(carl_m3_d / uarl_m3_d, 2)


def uarl_reliable(mains_km, connections, pressure_m):
    """Whether the system is large and dense enough for the UARL equation."""
    if not mains_km:
        return False
    return (connections >= UARL_MIN_CONNECTIONS
            and connections / mains_km >= UARL_MIN_DENSITY_CONN_KM
            and pressure_m >= UARL_MIN_PRESSURE_M)
