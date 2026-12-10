"""
Demand-driven extraction: the water the cities ask for sets how much the wells
extract, within each well's legal permit and pump capacity.

    required = sum of the cities' latest total demand
               - imported water
               - the volume of wells without any limit (they stay as measured)
    wells with a limit share `required` in proportion to their limits
    (chain.allocate_extraction_Mm3_yr)

Only wells on the estimated basis (ExtractionWater.extraction_basis) are allocated;
wells on the actual basis keep the utility's own figure (their volume counts as
fixed, like that of a well without a limit). The result is stored on each
estimated well as demand_extraction_Mm3_yr (by
signals._refresh_extraction_allocation, with update()), and from there it is
what volume_m3_d() and OPEX use. The measured current_extraction_Mm3_yr is
never overwritten. The pump energy, its cost and the emissions of an
estimated well follow the volume: the pump runs for the hours that volume needs
(chain.effective_operation_hours, at most 24 h, ExtractionWater.operation_hours()).

Simplification: one supply system. The demand of all cities is met by all active
wells and imports; the split of a well's water between the cities of its
watershed is done later, by population share (chain.watershed_population_share).

DAG edges: Total_Water_Demand -> Total_Extraction
"""
from django.db.models import F, FloatField, Sum
from django.db.models.expressions import ExpressionWrapper

from Energy.calculations import prices
from watersupply.calculations import chain


def total_demand_Mm3_yr():
    """Sum over cities of the demand of their latest year (Mm3/year); None without demand records."""
    from watersupply.models import TotalWaterDemand

    latest = (TotalWaterDemand.objects.order_by('city_id', '-year', '-id')
              .distinct('city_id').values_list('demandDay', flat=True))
    values = list(latest)
    if not values:
        return None
    return sum(values) * chain.DAYS_PER_YEAR


def imported_Mm3_yr():
    from watersupply.models import ImportedWater

    m3_d = ImportedWater.objects.filter(is_active=True).aggregate(t=Sum('quantity_m3_d'))['t'] or 0
    return m3_d * chain.DAYS_PER_YEAR / 1e6


def well_limit(well):
    """Mm3/year a well may extract (permit and pump capacity), None when it has neither."""
    return chain.extraction_limit_Mm3_yr(
        well.permit_Mm3_yr, chain.well_capacity_Mm3_yr(well.pumpMaxFlow_m3_s))


def well_volume_m3_d(well):
    """A well's volume in m3/day: the same priority as ExtractionWater.volume_m3_d() (estimated, actual, pump)."""
    if well.demand_extraction_Mm3_yr is not None:
        return well.demand_extraction_Mm3_yr * 1e6 / chain.DAYS_PER_YEAR
    if well.current_extraction_Mm3_yr is not None:
        return well.current_extraction_Mm3_yr * 1e6 / chain.DAYS_PER_YEAR
    if well.pumpflow_m3_s is not None:
        hours = well.OperationTime_h_day if well.OperationTime_h_day is not None else chain.HOURS_PER_DAY
        return well.pumpflow_m3_s * hours * chain.SECONDS_PER_HOUR
    return None


def well_cost_EUR_m3(well, year, cpi=None, electricity_EUR_kWh=None):
    """
    Full cost of a m3 of one well in `year`: labor, energy, chemicals, tax, CO2, drought damage and CAPEX
    (chain.well_cost_EUR_m3). The energy share is derived from the pump (rate x hours x the electricity price
    of the year, Energy.EnergyTariff / volume) when the pump data exist, else the stored energy_EUR_m3.
    The stored costs are priced in the well's `costYear` and inflated with the CPI `cpi` ({year: index}, default the
    stored Energy.ConsumerPriceIndex) to `year`; the pump energy (the year's electricity price) and the default
    CAPEX of the year are already that year's and are not.

    DAG edge: OPEX -> Water_Tariff_Afford
    """
    from Energy.models import EnergyTariff
    from watersupply.models import DEFAULT_ELECTRICITY_EUR_KWH

    volume = well_volume_m3_d(well)
    energy = None
    if well.pumpEnergyRate_kWh_h is not None:
        if electricity_EUR_kWh is None:
            electricity_EUR_kWh = EnergyTariff.electricity_price(year, DEFAULT_ELECTRICITY_EUR_KWH)
        energy = chain.pump_energy_EUR_m3(well.pumpEnergyRate_kWh_h, well.effective_hours(), volume, electricity_EUR_kWh)
    if cpi is None:
        from Energy.models import ConsumerPriceIndex

        cpi = dict(ConsumerPriceIndex.objects.values_list('year', 'index'))

    def priced(value):   # a stored cost in the prices of `year`
        return prices.project_value(value, well.costYear, year, cpi)

    if energy is None:
        energy = priced(well.energy_EUR_m3)
    capex = priced(well.capex_EUR_m3) if well.capex_EUR_m3 is not None else chain.default_capex_EUR_m3(year)
    return chain.well_cost_EUR_m3(priced(well.labor_EUR_m3), energy, priced(well.chemicals_EUR_m3), priced(well.tax_EUR_m3),
                                  priced(well.co2_cost_EUR_m3), priced(well.drought_damage_EUR_m3), capex)


def tariff_EUR_m3(year):
    """
    Cost-reflective water tariff of the supply system, EUR/m3: the cost per m3 of each active well
    (well_cost_EUR_m3) averaged with the wells' volumes as weights. None until every active well with a volume
    has its labor, energy, chemicals and tax known (a partial tariff would mislead), and without wells.
    One supply system, as in plan_allocation; imported water and treatment are not included.

    DAG edge: OPEX -> Water_Tariff_Afford
    """
    from Energy.models import ConsumerPriceIndex, EnergyTariff
    from watersupply.models import DEFAULT_ELECTRICITY_EUR_KWH, ExtractionWater

    cpi = dict(ConsumerPriceIndex.objects.values_list('year', 'index'))
    price = EnergyTariff.electricity_price(year, DEFAULT_ELECTRICITY_EUR_KWH)   # one lookup for every well
    rows = [(well_cost_EUR_m3(w, year, cpi, price), well_volume_m3_d(w))
            for w in ExtractionWater.objects.filter(is_active=True)]
    rows = [(cost, volume) for cost, volume in rows if volume]
    if any(cost is None for cost, _ in rows):
        return None
    return chain.volume_weighted_mean(rows)


def plan_allocation(extra_demand_Mm3_yr=0.0):
    """
    {well pk: Mm3/year} for the active wells with a limit, from the demand
    (see the module docstring). None when no demand is stored: then nothing is
    allocated and the wells keep their measured or pump volume.

    `extra_demand_Mm3_yr` is a what-if: demand added to (or, negative, taken from)
    the stored demand, e.g. a consumption slider; nothing is written.
    """
    from watersupply.models import ExtractionWater

    demand = total_demand_Mm3_yr()
    if demand is None:
        return None
    wells = list(ExtractionWater.objects.filter(is_active=True))
    limits = {w.pk: lim for w in wells
              if w.extraction_basis == ExtractionWater.ExtractionBasis.ESTIMATED
              and (lim := well_limit(w)) is not None}
    fixed_m3_d = (ExtractionWater.objects.filter(is_active=True)
                  .exclude(pk__in=limits)
                  .aggregate(t=Sum(ExtractionWater.volume_m3_d(allocated=False)))['t'] or 0)
    fixed = fixed_m3_d * chain.DAYS_PER_YEAR / 1e6
    required = demand + extra_demand_Mm3_yr - imported_Mm3_yr() - fixed
    return chain.allocate_extraction_Mm3_yr(required, limits)
