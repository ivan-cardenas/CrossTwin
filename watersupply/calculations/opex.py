"""
Yearly operating cost of the water supply system, in one place for the stored
OPEX record (OPEX.save) and the dashboard what-if (views.compute_indicators), so
both give the same number for the same volumes (rule 2 of the DAG contract).

    total = extraction (opex/m3 x volume; for a pumped well its energy share is left out)
          + pump energy (kWh/day x 365 x the electricity price of the well's province and year)
          + imported water (quantity x price)
          + treatment (mean UnitaryOPEX of the year x volume produced)
          + network maintenance (EUR/km x length)

`volumes` ({well pk: Mm3/year}) overrides the wells' extraction (the demand-driven
what-if of plan_allocation); the pump then runs the hours that volume needs.

DAG edges: Total_Extraction/Total_Water_Prod -> OPEX, Energy_Consumption -> OPEX,
           Imported_Water -> OPEX, WT_Cost -> OPEX, Network -> OPEX
"""
from django.db.models import Avg, ExpressionWrapper, F, FloatField, Sum

from watersupply.calculations import chain


def opex_total_EUR(year, volumes=None):
    """(total EUR/year, volume m3/year) of the active wells and imports; (0, 0) without cost data."""
    from administrative.models import Province
    from Energy.models import ElectricityCost
    from watersupply.models import (
        DEFAULT_ELECTRICITY_EUR_KWH, ExtractionWater, ImportedWater, PipeNetwork, WaterTreatment,
    )

    volumes = volumes or {}
    extraction_cost = extraction_volume = 0.0
    kwh_by_province = {}
    for well in ExtractionWater.objects.filter(is_active=True):
        overridden = well.pk in volumes
        Mm3 = volumes[well.pk] if overridden else (
            well.demand_extraction_Mm3_yr if well.demand_extraction_Mm3_yr is not None
            else well.current_extraction_Mm3_yr)
        volume = Mm3 * 1e6 if Mm3 is not None else None
        if volume is not None:
            extraction_volume += volume
        demand_driven = overridden or well.demand_extraction_Mm3_yr is not None
        hours = (chain.effective_operation_hours(volumes[well.pk] if overridden else well.demand_extraction_Mm3_yr,
                                                 well.pumpflow_m3_s, well.OperationTime_h_day)
                 if demand_driven and well.pumpflow_m3_s and well.pumpflow_m3_s > 0 else well.OperationTime_h_day)
        pumped = well.pumpEnergyRate_kWh_h is not None and hours is not None
        if well.opex_EUR_m3 is not None and volume is not None:
            share = well.opex_EUR_m3 - (well.energy_EUR_m3 or 0.0) if pumped else well.opex_EUR_m3
            extraction_cost += share * volume
        if pumped:
            province_id = Province.objects.filter(geom__contains=well.geom).values_list('pk', flat=True).first()
            kwh_by_province[province_id] = kwh_by_province.get(province_id, 0.0) + well.pumpEnergyRate_kWh_h * hours
    energy_cost = sum(
        chain.energy_cost_EUR_yr(kwh, ElectricityCost.price(province_id, year, DEFAULT_ELECTRICITY_EUR_KWH))
        for province_id, kwh in kwh_by_province.items())

    imported = ImportedWater.objects.filter(is_active=True).aggregate(
        cost=Sum(ExpressionWrapper(F('quantity_m3_d') * 365.0 * F('price_EUR_m3'), output_field=FloatField())),
        volume=Sum(ExpressionWrapper(F('quantity_m3_d') * 365.0, output_field=FloatField())))
    volume = extraction_volume + (imported['volume'] or 0)
    treatment_unit = WaterTreatment.objects.filter(year=year).aggregate(
        avg=Avg('UnitaryOPEX_EUR_m3'))['avg'] or 0
    network = PipeNetwork.objects.aggregate(
        cost=Sum(ExpressionWrapper(F('maitenanceCost_EUR_km') * F('length_km'), output_field=FloatField())))['cost'] or 0
    total = extraction_cost + energy_cost + (imported['cost'] or 0) + treatment_unit * volume + network
    return total, volume
