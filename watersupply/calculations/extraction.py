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


def plan_allocation():
    """
    {well pk: Mm3/year} for the active wells with a limit, from the demand
    (see the module docstring). None when no demand is stored: then nothing is
    allocated and the wells keep their measured or pump volume.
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
    required = demand - imported_Mm3_yr() - fixed
    return chain.allocate_extraction_Mm3_yr(required, limits)
