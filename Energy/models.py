from django.contrib.gis.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from administrative.models import Province, City, Neighborhood
from django.conf import settings

COORDINATE_SYSTEM = settings.COORDINATE_SYSTEM

# Create your models here.

class EnergyTariff(models.Model):
    """
    National mean consumer energy tariffs of a year, including VAT: CBS StatLine 85592NED "Gemiddelde
    energietarieven voor consumenten" (catalog CBS_Energy_Tariffs, importer/cbs_energy_tariffs.py). Variable
    prices are the contract price plus energy tax (and the ODE levy up to 2022); the fixed charges are the
    network operator's transport tariff and the supplier's fixed delivery charge. Priced by
    Energy/calculations/chain.py::household_energy_cost.
    """
    year = models.IntegerField(unique=True)
    gasTransport_EUR_yr = models.FloatField(help_text="Gas transport (network) tariff, EUR a year per connection")
    gasFixed_EUR_yr = models.FloatField(help_text="Gas fixed delivery charge, EUR a year")
    gasVariable_EUR_m3 = models.FloatField(help_text="Gas contract price, EUR/m3")
    gasTax_EUR_m3 = models.FloatField(help_text="Gas energy tax plus ODE levy, EUR/m3")
    elecTransport_EUR_yr = models.FloatField(help_text="Electricity transport (network) tariff, EUR a year per connection")
    elecFixed_EUR_yr = models.FloatField(help_text="Electricity fixed delivery charge, EUR a year")
    elecVariable_EUR_kWh = models.FloatField(help_text="Electricity contract price, EUR/kWh")
    elecTax_EUR_kWh = models.FloatField(help_text="Electricity energy tax plus ODE levy, EUR/kWh")
    taxReduction_EUR_yr = models.FloatField(help_text="Energy tax reduction per electricity connection, EUR a year (negative)")
    cbsTable = models.CharField(max_length=20, default="85592NED", help_text="CBS table the tariffs come from")
    last_updated = models.DateTimeField(default=timezone.now)

    @classmethod
    def electricity_price(cls, year, default=None):
        """
        EUR/kWh of the electricity an installation draws in `year` (pumps, treatment): the tariff of that year, else
        the nearest observed one inflated with the CPI (prices.tariff_for_year), else `default`.

        DAG edge: Energy_Cost -> Energy_Consumption
        """
        from Energy.calculations import chain, prices

        if year is None:
            return default
        history = [chain.tariff_dict(t) for t in cls.objects.all()]
        cpi = dict(ConsumerPriceIndex.objects.values_list('year', 'index'))
        price = chain.pump_electricity_price_EUR_kWh(prices.tariff_for_year(history, year, cpi))
        return default if price is None else price

    @classmethod
    def latest_year(cls):
        """Year of the newest tariff row, None without any."""
        return cls.objects.order_by('-year').values_list('year', flat=True).first()

    @classmethod
    def for_year(cls, year):
        """That year's tariffs, else the latest earlier, else the earliest later; None without any."""
        return (cls.objects.filter(year__lte=year).order_by('-year').first()
                or cls.objects.filter(year__gt=year).order_by('year').first())

    def __str__(self):
        return f"Energy tariffs {self.year}"

    class Meta:
        verbose_name = "Energy tariff"
        verbose_name_plural = "Energy tariffs"


class ConsumerPriceIndex(models.Model):
    """
    National consumer price index (all households, all spending) of a year: CBS StatLine 83131NED, 2015 = 100
    (catalog CBS_CPI, importer/cbs_cpi.py). Inflates the household tariffs (energy, water) to the years beyond
    their observation: Energy/calculations/prices.py.
    """
    year = models.IntegerField(unique=True)
    index = models.FloatField(help_text="CPI, 2015 = 100")
    change_pct = models.FloatField(null=True, blank=True, help_text="Change against the previous year, %")
    cbsTable = models.CharField(max_length=20, default="83131NED", help_text="CBS table the index comes from")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"CPI {self.year}: {self.index}"

    class Meta:
        verbose_name = "Consumer price index"
        verbose_name_plural = "Consumer price index"


class EnergyEfficiencyLabels(models.Model):
    id = models.AutoField(primary_key=True)
    label = models.CharField(max_length=10, choices=[('A+++', 'A+++'),('A++', 'A++'), ('A+', 'A+'), ('A', 'A'), ('B', 'B'), ('C', 'C'), ('D', 'D'), ('E', 'E'), ('F', 'F'), ('G', 'G')],
                             help_text="Energy efficiency label (e.g., A++, A+, B, C, etc.)")
    description = models.TextField(help_text="Detailed description of the energy efficiency label.")
    
    def __str__(self):
        return self.label
    
    class Meta:
        verbose_name = "Energy Label"
        verbose_name_plural = "Energy Labels"