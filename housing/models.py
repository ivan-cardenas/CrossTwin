from django.contrib.gis.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.conf import settings

from builtup.models import Property
from .calculations import chain

COORDINATE_SYSTEM = settings.COORDINATE_SYSTEM
AFFORDABILITY_STRESS_LEVELS = [('low', 'Low'), ('moderate', 'Moderate'), ('high', 'High')] #TODO: check if these are the right thresholds for the affordability stress levels,
                                                                            #  or if we should use different thresholds based on the literature


class HouseholdSize(models.Model):
    """
    Average number of persons per private household (= per occupied home) of a
    City and year. Only the households are imported (CBS 86291NED, catalog
    CBS_Households; City.pk is the gemeente number). The population is not a
    second import: it is the median forecast already stored in
    administrative.PopulationProjection (CBS_PopulationForecast) for that city
    and year, and `average_size` = population / households. Both are derived in
    `save()` and re-derived by housing/signals.py when a forecast arrives later,
    so the two imports can run in either order. Years without a forecast
    (before 2023) have no average; a manually entered `population` is kept
    for them.

    Feeds the dashboard's "persons per home" slider, `HousingSupplyDemand`
    (demand = population / average_size) and `builtup.Property.residents`
    (each dwelling is occupied by this average); see housing/signals.py.

    DAG edges: Total_Population -> Household_Size (ratio)
    """
    id = models.AutoField(primary_key=True)
    city = models.ForeignKey("administrative.City", verbose_name="City", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year (1 January) of the household data")
    households = models.IntegerField(null=True, blank=True, help_text="Private households (CBS 86291NED)")
    onePersonHouseholds = models.IntegerField(null=True, blank=True, help_text="One-person households (CBS 86291NED, GrootteVanHetHuishouden 1011400, catalog CBS_OnePersonHouseholds)")
    population = models.IntegerField(null=True, blank=True, help_text="Population of the year: the median forecast of PopulationProjection when there is one (derived), else as entered")
    average_size = models.FloatField(null=True, blank=True, help_text="Average persons per household = population / households (derived)")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Household size {self.year} for {self.city_id}: {self.average_size}"

    def derive(self):
        """(population, average_size) from the stored forecast; the current values where it has none."""
        from administrative.models import PopulationProjection
        from administrative.calculations.population import DEFAULT_SCENARIO

        projected = PopulationProjection.objects.filter(
            city_id=self.city_id, year=self.year, scenario=DEFAULT_SCENARIO,
        ).values_list('population', flat=True).first()
        population = projected if projected is not None else self.population
        size = chain.average_household_size(population, self.households)
        return population, size if size is not None else self.average_size

    def save(self, *args, **kwargs):
        self.population, self.average_size = self.derive()
        # update_or_create() (the CBS importer) saves with update_fields = the
        # columns it was handed; without this the derived columns are never written.
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"population", "average_size"}
        super().save(*args, **kwargs)

    @classmethod
    def for_year(cls, city, year):
        """Record of `year`, else the closest earlier one, else the earliest later one (with an average)."""
        records = cls.objects.filter(city=city, average_size__isnull=False)
        return (records.filter(year__lte=year).order_by('-year').first()
                or records.order_by('year').first())

    @classmethod
    def latest(cls, city_id):
        return cls.objects.filter(city_id=city_id, average_size__isnull=False).order_by('-year').first()

    class Meta:
        verbose_name = "Household Size"
        verbose_name_plural = "Household Sizes"
        constraints = [models.UniqueConstraint(fields=['city', 'year'], name='unique_household_size_city_year')]


# Create your models here.
class HousingSupplyDemand(models.Model):
    id = models.AutoField(primary_key=True)
    city = models.ForeignKey("administrative.City", verbose_name="City", on_delete=models.DO_NOTHING, null=True, blank=True)
    neighborhood = models.ForeignKey("administrative.Neighborhood", verbose_name="Neighborhood", on_delete=models.DO_NOTHING, null=True, blank=True)
    year = models.IntegerField(help_text="Year of the housing supply/demand data")
    supply_units = models.IntegerField(help_text="Dwelling stock at the end of the year (CBS 86098NED EindstandVoorraad, Q4)")
    demand_units = models.IntegerField(null=True, blank=True, help_text="Number of housing units demanded = baseline population of the year / average household size (derived for city records; a stored value is kept without both inputs)")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Housing Supply/Demand {self.year} for {self.neighborhood}"

    def save(self, *args, **kwargs):
        """
        Housing demand follows the population: homes needed = baseline
        population of the year / average persons per home.

        DAG edges: Total_Population, Household_Size -> Housing_Demand
        """
        if self.city_id:
            size = HouseholdSize.for_year(self.city_id, self.year)
            population, _partial = chain.baseline_population(self.city, self.year)
            demand = chain.demand_units(population, size.average_size if size else None)
            if demand is not None:
                self.demand_units = demand
                if kwargs.get("update_fields"):
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"demand_units"}
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Housing Supply and Demand"
        verbose_name_plural = "Housing Supply and Demand Records"
          
class ScenarioHousingNeed(models.Model):
    """
    Homes needed for the population of a stored KNMI'23 climate scenario run
    (weather.ClimateScenarioRun: its population year, CBS variant and extra
    growth; 2100 = trend extrapolation), against the current stock and the
    baseline year. Same equation as HousingSupplyDemand (chain.demand_units);
    the household size is HouseholdSize.for_year, i.e. the latest CBS year
    held constant beyond it. HousingSupplyDemand is not changed. Created by
    housing/signals.py when a run is saved. Not a map layer.
    """
    registry_hidden = True

    run = models.OneToOneField("weather.ClimateScenarioRun", on_delete=models.CASCADE, related_name="housing_need")
    city = models.ForeignKey("administrative.City", on_delete=models.DO_NOTHING, null=True, blank=True, related_name="+")
    year = models.IntegerField(null=True, blank=True)
    population = models.IntegerField(null=True, blank=True)
    population_extrapolated = models.BooleanField(default=False)
    household_size = models.FloatField(null=True, blank=True)
    household_size_year = models.IntegerField(null=True, blank=True, help_text="Year of the CBS household size used (held constant after it)")
    dwellings_needed = models.IntegerField(null=True, blank=True)
    stock_units = models.IntegerField(null=True, blank=True, help_text="Latest HousingSupplyDemand.supply_units up to the baseline year")
    stock_year = models.IntegerField(null=True, blank=True)
    gap_units = models.IntegerField(null=True, blank=True, help_text="dwellings_needed - stock_units (negative = surplus)")
    baseline_population = models.IntegerField(null=True, blank=True)
    baseline_dwellings_needed = models.IntegerField(null=True, blank=True)
    last_updated = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Scenario Housing Need"
        verbose_name_plural = "Scenario Housing Needs"

    def save(self, *args, **kwargs):
        """
        DAG edges: Total_Population, Household_Size -> Housing_Demand
        dwellings_needed = chain.demand_units(population of the run's year, household size)
        gap = chain.dwelling_gap(needed, stock)
        """
        from administrative.calculations.population import get_population, is_extrapolated

        run = self.run
        if self.city_id is None:
            self.city = run.city
        self.year = run.population_year
        if self.city is not None:
            self.population = get_population(self.city, self.year, run.population_variant, run.population_growth_pct)
            self.population_extrapolated = is_extrapolated(self.city, self.year)
            self.baseline_population = get_population(self.city, run.baseline_year, run.population_variant, 0)
            size = HouseholdSize.for_year(self.city, self.year)
            if size is not None:
                self.household_size = round(size.average_size, 3)
                self.household_size_year = size.year
                self.dwellings_needed = chain.demand_units(self.population, size.average_size)
                baseline_size = HouseholdSize.for_year(self.city, run.baseline_year)
                self.baseline_dwellings_needed = chain.demand_units(
                    self.baseline_population, baseline_size.average_size if baseline_size else None)
            stock = (HousingSupplyDemand.objects.filter(city=self.city, year__lte=run.baseline_year)
                     .order_by('-year', '-id').first()
                     or HousingSupplyDemand.objects.filter(city=self.city).order_by('year', 'id').first())
            if stock is not None:
                self.stock_units, self.stock_year = stock.supply_units, stock.year
            self.gap_units = chain.dwelling_gap(self.dwellings_needed, self.stock_units)
        self.last_updated = timezone.now()
        super().save(*args, **kwargs)


class HousingProject(models.Model):
    id=models.AutoField(primary_key=True)
    neighborhood = models.ForeignKey("administrative.Neighborhood", verbose_name="Neighborhood", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year of the housing project data")
    year_expected_completion = models.IntegerField(help_text="Year of expected completion of the housing project")
    project_name = models.CharField(max_length=100, help_text="Name of the housing project")
    project_description = models.TextField(blank=True, default="", help_text="Description of the housing project")
    project_area = models.FloatField(help_text="Area of the housing project in square meters")
    project_units = models.IntegerField(help_text="Number of housing units in the project")
    STATUS_CHOICES = [("planned", "Planned"), ("completed", "Completed")]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="planned", help_text="Completed projects with a generated layout become streets, buildings and dwellings (DAG edge New_Units -> Buildings, housing/signals.py)")
    # Every parameter of the neighbourhood generator (typology, sizes, angle,
    # generator_version), as resolved by builtup/calculations/generative.py::resolve_params,
    # so the stored layout can be regenerated exactly.
    generator_params = models.JSONField(null=True, blank=True, help_text="Neighbourhood generator parameters of the layout (builtup/calculations/generative.py); empty = no generated layout")
    geom = models.MultiPolygonField(srid=COORDINATE_SYSTEM)
    last_updated = models.DateTimeField(default=timezone.now)
    
    def __str__(self):
        return f"Housing Project {self.year} for {self.neighborhood}"
    
    class Meta:
        verbose_name = "Housing Project"
        verbose_name_plural = "Housing Projects"
        
class CentralBankPolicy(models.Model):
    id = models.AutoField(primary_key=True)
    province = models.ForeignKey("administrative.Province", verbose_name="Province", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year of the policy data")
    interest_rate = models.FloatField(help_text="Central bank interest rate in percentage (%)")
    LTV_limit = models.FloatField(help_text="Loan-to-Value limit in percentage (%)")
    LTI_limit = models.FloatField(help_text="Loan-to-Income limit in percentage (%)")
    last_updated = models.DateTimeField(default=timezone.now)
    
    def __str__(self):
        return f"Central Bank Policy {self.year} for {self.province}"
    
    class Meta:
        verbose_name = "Central Bank Policy"
        verbose_name_plural = "Central Bank Policies"


class CreditSupplyConditions(models.Model):
    id = models.AutoField(primary_key=True)
    province = models.ForeignKey("administrative.Province", verbose_name="Province", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year of the credit supply conditions data")
    mortgageRate = models.FloatField(help_text="Mortgage rate in percentage (%)")
    mortgage_approval_rate = models.FloatField(help_text="Mortgage approval rate in percentage (%)")
    average_down_payment = models.FloatField(help_text="Average down payment as a percentage of property value (%)")
    last_updated = models.DateTimeField(default=timezone.now)
    
    def __str__(self):
        return f"Credit Supply Conditions {self.year} for {self.province}"
    
    class Meta:
        verbose_name = "Credit Supply Conditions"
        verbose_name_plural = "Credit Supply Conditions Records"

class Mortgage(models.Model):
    id= models.AutoField(primary_key=True)
    property = models.ForeignKey("builtup.Property", verbose_name="Property", on_delete=models.DO_NOTHING)
    totalLoanAmount = models.FloatField(help_text="Total loan amount in EUR")
    interestRate = models.FloatField(help_text="Mortgage interest rate in percentage (%)")
    loanTermYears = models.IntegerField(help_text="Loan term in years")
    downPayment = models.FloatField(help_text="Down payment in EUR")
    monthlyPayment = models.FloatField(help_text="Monthly payment in EUR")
    last_updated = models.DateTimeField(default=timezone.now)
    
    def __str__(self):
        return f"Mortgage for {self.property}"
    
    class Meta:
        verbose_name = "Mortgage"
        verbose_name_plural = "Mortgages"
            
class Rentals(models.Model):
    """
    A rented dwelling: a property with a Rentals row is rented, one without is owner-occupied.
    Rows entered by hand stay as they are; `generated` rows come from housing/calculations/tenure.py
    (a seeded random draw of the CBS rental share, rent = the CBS mean of the municipality's tenants) and
    are replaced when it runs again. `method` names the share, rent year and seed.

    DAG edge: Property -> Rent
    """
    id = models.AutoField(primary_key=True)
    property = models.ForeignKey("builtup.Property", verbose_name="Property", on_delete=models.DO_NOTHING)
    monthlyRent = models.FloatField(help_text="Monthly rent in EUR")
    annualRent = models.FloatField(help_text="Annual rent in EUR")
    priceToRentRatio = models.FloatField(help_text="Price-to-rent ratio")
    landlord = models.CharField(max_length=20, blank=True, default="", help_text="Landlord type: corporation or private (tenure draw)")
    generated = models.BooleanField(default=False, help_text="Assigned by the tenure draw (tenure.py), not entered")
    method = models.CharField(max_length=255, blank=True, default="", help_text="Source of the rented status and of the rent, with the seed")
    rentBasis_EUR_per_sqm = models.FloatField(null=True, blank=True, help_text="Rent per m2 and month before the value factor (the asking rent of the city, or the CBS mean rent over the mean value x area of its rentals); set by the tenure draw")
    referencePrice_EUR_per_sqm = models.FloatField(null=True, blank=True, help_text="Mean modelled price per m2 of the city's dwellings at the draw: the price a dwelling's value is compared with")
    valueElasticity = models.FloatField(null=True, blank=True, help_text="Elasticity of the rent to the dwelling's value (1 private, WWS-damped for corporations)")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Rental for {self.property}"

    def value_rent(self):
        """
        The rent of a generated rental from its dwelling's current value and area: basis x (modelled price / reference)^
        elasticity x area (chain.dwelling_rent). None for an entered rental or when an input is missing (the stored rent
        then stays). The reference price and the group basis are those of the draw, so the CBS mean of the group holds at
        the draw; after a repricing the rents follow the new values around that basis.
        """
        prop = self.property
        if not (self.generated and self.rentBasis_EUR_per_sqm and prop.modelledPrice_EUR_per_sqm
                and self.referencePrice_EUR_per_sqm):
            return None
        elasticity = 1.0 if self.valueElasticity is None else self.valueElasticity
        factor = chain.value_factor(prop.modelledPrice_EUR_per_sqm, self.referencePrice_EUR_per_sqm, elasticity)
        return chain.dwelling_rent(self.rentBasis_EUR_per_sqm, factor, prop.livingArea or prop.grossArea)

    def save(self, *args, **kwargs):
        # A generated rent follows the dwelling's value: basis x (modelled price / reference)^elasticity x area. A missing
        # input keeps the stored rent.
        rent = self.value_rent()
        if rent:
            self.monthlyRent = rent
        # Property has no `price`; use the sale price, else the listing price.
        price = self.property.salePrice_EUR or self.property.listingPrice_EUR
        self.annualRent, self.priceToRentRatio = chain.rent_terms(self.monthlyRent, price)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Rental"
        verbose_name_plural = "Rentals"


class RentLevel(models.Model):
    """
    Mean monthly rent of the tenants of a municipality and year, per landlord type (CBS StatLine 85950NED
    "Woonlasten", tenants of a housing corporation and tenants of other landlords, all household types;
    catalog CBS_Housing_Costs). CBS publishes no rent level below the municipality:
    the municipality's mean is the rent of every dwelling of that landlord type the tenure draw rents out
    there. The rent is the "totale woonlasten" minus the "bijkomende woonlasten" (energy, water, levies),
    derived in save(). These are the rents of the whole stock (regulated corporation rents pull them
    down), not asking rents of new lets.
    """
    id = models.AutoField(primary_key=True)
    city = models.ForeignKey("administrative.City", verbose_name="City", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year of the CBS figures")
    corpTotalCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean total housing cost of tenants of a housing corporation, EUR/month (CBS TotaleWoonlasten)")
    corpAncillaryCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean ancillary housing cost of those tenants, EUR/month (CBS BijkomendeWoonlasten)")
    corpHouseholds = models.IntegerField(null=True, blank=True, help_text="Tenant households of housing corporations (CBS AantalHuishoudens, x 1 000 in the table)")
    privateTotalCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean total housing cost of tenants of other landlords, EUR/month (CBS TotaleWoonlasten)")
    privateAncillaryCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean ancillary housing cost of those tenants, EUR/month (CBS BijkomendeWoonlasten)")
    privateHouseholds = models.IntegerField(null=True, blank=True, help_text="Tenant households of other landlords (CBS AantalHuishoudens, x 1 000 in the table)")
    corpRent = models.FloatField(null=True, blank=True, editable=False, help_text="Mean monthly rent, corporation tenants, EUR = total - ancillary housing cost; derived")
    privateRent = models.FloatField(null=True, blank=True, editable=False, help_text="Mean monthly rent, tenants of other landlords, EUR; derived")
    monthlyRent = models.FloatField(null=True, blank=True, editable=False, help_text="Mean monthly rent of all tenants, EUR (household-weighted mean of the two); derived")
    source = models.CharField(max_length=100, default="CBS 85950NED", help_text="Data provider")
    last_updated = models.DateTimeField(default=timezone.now)

    DERIVED = ("corpRent", "privateRent", "monthlyRent", "last_updated")

    def save(self, *args, **kwargs):
        self.corpRent = chain.rent_from_housing_cost(self.corpTotalCost_EUR, self.corpAncillaryCost_EUR)
        self.privateRent = chain.rent_from_housing_cost(self.privateTotalCost_EUR, self.privateAncillaryCost_EUR)
        self.monthlyRent = chain.mean_rent(self.corpRent, self.corpHouseholds, self.privateRent, self.privateHouseholds)
        self.last_updated = timezone.now()
        # update_or_create() (the CBS importer) saves with update_fields = the imported columns only
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | set(self.DERIVED)
        super().save(*args, **kwargs)

    @property
    def corpShare_pct(self):
        """Share of the tenant households that rent from a housing corporation, %."""
        return chain.corporation_share_pct(self.corpHouseholds, self.privateHouseholds)

    def rent_of(self, landlord):
        """Rent of a landlord type ('corporation' / 'private'), else the all-tenant mean."""
        rent = {chain.CORPORATION: self.corpRent, chain.PRIVATE: self.privateRent}.get(landlord)
        return rent or self.monthlyRent

    def __str__(self):
        return f"Rent {self.year} for {self.city_id}: {self.monthlyRent}"

    class Meta:
        verbose_name = "Rent level"
        verbose_name_plural = "Rent levels"
        unique_together = ("city", "year")


class MarketRent(models.Model):
    """
    Asking rent per m2 per month of a city and quarter, as Pararius publishes it for the large Dutch cities
    (the Flourish chart of the catalog entry PARARIUS_RENT; quarterly, from Q1 2021). `region` is the name as
    published ("National" for the national figure, which has no city); `city` is the municipality it is matched
    to by name (Den Bosch, The Hague, Hoofddorp, Voorburg and Zaandam are matched to their municipality), null
    when it matches none of the imported cities. A private rental in the city pays this rent times its area
    (housing/calculations/tenure.py), the way the WOZ value per m2 prices a dwelling from its area.
    """
    id = models.AutoField(primary_key=True)
    region = models.CharField(max_length=100, help_text="Name of the city as published")
    city = models.ForeignKey("administrative.City", null=True, blank=True, verbose_name="City", on_delete=models.DO_NOTHING, help_text="Municipality the name is matched to")
    year = models.IntegerField(help_text="Year of the quarter")
    quarter = models.IntegerField(help_text="Quarter of the year (1-4)")
    rent_EUR_per_sqm = models.FloatField(help_text="Asking rent, EUR per m2 per month")
    source = models.CharField(max_length=100, default="Pararius", help_text="Data provider")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.region} Q{self.quarter} {self.year}: {self.rent_EUR_per_sqm} EUR/m2"

    class Meta:
        verbose_name = "Market rent"
        verbose_name_plural = "Market rents"
        unique_together = ("region", "year", "quarter")


class HousePriceIndex(models.Model):
    """
    National price index of existing own homes of a year (CBS StatLine 85773ENG, "Existing own homes; purchase
    prices, price indices 2020=100", annual values, importer/cbs_hpi.py). The index is as published (2020 = 100).

    It is the national series, the same for every area (CBS publishes no finer index). The dashboard does not show
    it as the area's own price history: that is the area's CBS WOZ value per m2 (WOZValue), rebased to
    chain.HPI_BASE_YEAR = 100. This index extends it beyond the area's last observed year (chain.hpi_local_curve) and
    is itself extrapolated to 2100 with a fading growth (chain.hpi_curve). It is the card's curve only when the area
    has no WOZ values.

    A stored input: no DAG edge derives it.
    """
    id = models.AutoField(primary_key=True)
    year = models.IntegerField(unique=True, help_text="Calendar year")
    index_value = models.FloatField(help_text="Price index of the selling prices as published (2020 = 100)")
    changeYoY_pct = models.FloatField(null=True, blank=True, help_text="Change against the previous year, %")
    soldHomes = models.IntegerField(null=True, blank=True, help_text="Existing homes sold in the year")
    avgPurchasePrice_EUR = models.FloatField(null=True, blank=True, help_text="Average purchase price, EUR")
    cbsTable = models.CharField(max_length=20, blank=True, help_text="CBS StatLine table the values come from")
    source = models.CharField(max_length=100, default="CBS StatLine 85773ENG", help_text="Data provider")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"House Price Index {self.year}: {self.index_value}"

    class Meta:
        verbose_name = "House Price Index"
        verbose_name_plural = "House Price Index Records"
        ordering = ["year"]


class MortgageRate(models.Model):
    """
    A monthly interest rate on loans for house purchase of Dutch households, from the DNB MFI statistics
    "household deposits and loans, interest rates (month)" (importer/dnb_mortgage.py): one row per month and
    series (instrument, new business / outstanding, original maturity, initial rate fixation), % per year.

    The dashboard's mortgage-rate slider starts at the yearly mean of the headline series
    (chain.MORTGAGE_HEADLINE: new business, all loans for house purchase, all fixation periods).
    A stored input, no DAG edge.
    """
    registry_hidden = True

    id = models.AutoField(primary_key=True)
    year = models.IntegerField(db_index=True)
    month = models.IntegerField(help_text="Month 1-12")
    instrument = models.CharField(max_length=100, help_text="DNB instrument, e.g. 'Loans for house purchasing - Total'")
    flowType = models.CharField(max_length=40, help_text="New business or Outstanding amounts")
    maturity = models.CharField(max_length=40, help_text="Original maturity")
    rateFixation = models.CharField(max_length=60, help_text="Initial rate fixation period")
    ratePct = models.FloatField(help_text="Interest rate, % per year")
    source = models.CharField(max_length=100, default="DNB MFI interest rate statistics", help_text="Data provider")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.instrument} {self.flowType} {self.year}-{self.month:02d}: {self.ratePct}%"

    class Meta:
        verbose_name = "Mortgage rate"
        verbose_name_plural = "Mortgage rates"
        ordering = ["year", "month"]
        constraints = [models.UniqueConstraint(
            fields=["year", "month", "instrument", "flowType", "maturity", "rateFixation"], name="uniq_mortgage_rate_series_month")]


class WOZValue(models.Model):
    """
    Mean WOZ value of the dwellings of a neighborhood (CBS "Kerncijfers wijken
    en buurten", one table per year, catalog entries CBS_WOZ_<year>) and the WOZ
    value per m2 derived from it. The price model and the dashboard use the newest
    table year available, not a year shifted to a valuation date.

    The floor area is the mean BAG usable area of the neighborhood's dwellings at
    the time of the import (housing/calculations/woz.py), stored with its dwelling
    count.

    The map layer is the proxy `WOZValueLatest` (latest year per neighborhood,
    painted by WOZ value per m2); this table holds every year and is not a layer.

    Stored input plus one derived ratio, no DAG edge.
    """
    registry_hidden = True

    id = models.AutoField(primary_key=True)
    neighborhood = models.ForeignKey("administrative.Neighborhood", verbose_name="Neighborhood", on_delete=models.DO_NOTHING, related_name="woz_values")
    year = models.IntegerField(help_text="CBS table year")
    avgWOZ_EUR = models.FloatField(null=True, blank=True, help_text="Mean WOZ value of the dwellings, EUR (CBS publishes x 1 000 EUR)")
    dwellings = models.IntegerField(null=True, blank=True, help_text="Dwelling stock (CBS Woningvoorraad)")
    meanArea_sqm = models.FloatField(null=True, blank=True, help_text="Mean BAG usable area of the dwellings inside the neighborhood, m2 (housing/calculations/woz.py)")
    areaDwellings = models.IntegerField(null=True, blank=True, help_text="Dwellings the mean area is taken over")
    woz_per_sqm = models.FloatField(null=True, blank=True, editable=False, help_text="Mean WOZ value / mean dwelling area, EUR/m2; derived")
    cbs_table_id = models.CharField(max_length=20, blank=True, help_text="CBS StatLine table the value comes from")
    source = models.CharField(max_length=100, default="CBS Kerncijfers wijken en buurten", help_text="Data provider")
    method = models.CharField(max_length=100, blank=True, editable=False, help_text="Method of the per-m2 value (chain.WOZ_METHOD)")
    geom = models.MultiPolygonField(srid=COORDINATE_SYSTEM, null=True, blank=True, help_text="Copy of the neighborhood's geometry, for the map layer")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"WOZ {self.year} of {self.neighborhood_id}: {self.avgWOZ_EUR}"

    def save(self, *args, **kwargs):
        self.geom = self.neighborhood.geom
        self.woz_per_sqm = chain.woz_per_sqm(self.avgWOZ_EUR, self.meanArea_sqm)
        self.method = chain.WOZ_METHOD if self.woz_per_sqm is not None else ""
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"woz_per_sqm", "method", "geom"}
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "WOZ value"
        verbose_name_plural = "WOZ values"
        constraints = [models.UniqueConstraint(fields=["neighborhood", "year"], name="unique_woz_neighborhood_year")]


class _LatestWOZ(models.Manager):
    def get_queryset(self):
        newest = (WOZValue.objects.filter(neighborhood=models.OuterRef("neighborhood"))
                  .order_by("-year").values("year")[:1])
        return super().get_queryset().filter(year=models.Subquery(newest), geom__isnull=False)


class WOZValueLatest(WOZValue):
    """Map layer: the WOZ value per m2 of each neighborhood, latest table year."""
    registry_hidden = False
    objects = _LatestWOZ()

    class Meta:
        proxy = True
        verbose_name = "WOZ value per m2 (latest year)"
        verbose_name_plural = "WOZ value per m2 (latest year)"


class PostcodePrice(models.Model):
    """
    The WOZ value per m2 of a PC6 postcode area and its frozen accessibility baseline: the rows the hedonic price
    model is fitted on (design `cross_section`, unit `postcode6`; housing/calculations/postcode_woz.py).

    The mean WOZ value and the dwelling count are CBS's postcode statistics (administrative.Postcode6); the mean
    area is the BAG usable area of the dwellings with that BAG postcode, so the per-m2 value is a ratio of two
    means, as for housing.WOZValue. `areaDwellings` / `dwellings` is the coverage the fit checks: a postcode area
    whose BAG dwellings are only partly loaded has a thin, possibly skewed mean area.

    The baseline (the mean score per mode and the mean value per mode and amenity category) is frozen when the row
    is first written (never refreshed by a receiver), so a later amenity or network change is measured against the
    state the price level belongs to. A row frozen before the categories existed gets them once, at the next fit.
    """
    registry_hidden = True
    id = models.AutoField(primary_key=True)
    postcode6 = models.CharField(max_length=6, db_index=True, help_text="PC6 code (administrative.Postcode6.code)")
    postcode4 = models.CharField(max_length=4, db_index=True, editable=False)
    year = models.IntegerField(help_text="Year of the CBS postcode statistics (administrative.Postcode6.dataYear)")
    avgWOZ_EUR = models.FloatField(null=True, blank=True, help_text="Mean WOZ value of the dwellings, EUR (CBS)")
    dwellings = models.IntegerField(null=True, blank=True, help_text="Dwellings (CBS aantalWoningen)")
    multiFamilyShare_pct = models.FloatField(null=True, blank=True, help_text="Multi-family dwellings, % of the dwellings (CBS)")
    rentalShare_pct = models.FloatField(null=True, blank=True, help_text="Rental dwellings, % (CBS)")
    meanArea_sqm = models.FloatField(null=True, blank=True, help_text="Mean BAG usable area of the dwellings with this postcode, m2")
    areaDwellings = models.IntegerField(null=True, blank=True, help_text="Dwellings the mean area is taken over")
    woz_per_sqm = models.FloatField(null=True, blank=True, editable=False, help_text="Mean WOZ value / mean dwelling area, EUR/m2; derived")
    method = models.CharField(max_length=100, blank=True, editable=False, help_text="Method of the per-m2 value (chain.WOZ_METHOD)")
    neighborhood = models.ForeignKey("administrative.Neighborhood", null=True, blank=True, on_delete=models.DO_NOTHING, related_name="+", help_text="Neighborhood under the area's point on surface")
    city = models.ForeignKey("administrative.City", null=True, blank=True, on_delete=models.DO_NOTHING, related_name="+", help_text="Municipality under the area's point on surface")
    baselineAccessWalk = models.FloatField(null=True, blank=True, help_text="Mean walk accessibility score (0-100) of the area's residential buildings when frozen")
    baselineAccessBike = models.FloatField(null=True, blank=True, help_text="Mean bike accessibility score (0-100) when frozen")
    baselineCategories = models.JSONField(default=dict, blank=True, help_text="{'mode:category': mean value 0-100} of the area's residential buildings when frozen: the baseline of each term of the price model")
    baselineMethod = models.CharField(max_length=60, blank=True, help_text="Accessibility method stamp of the frozen baseline (builtup chain.METHOD_STAMP)")
    baselineSnapshot = models.DateField(null=True, blank=True, help_text="Network snapshot date of the frozen baseline")
    dsmSd_m = models.FloatField(null=True, blank=True, help_text="Standard deviation of the digital surface model cells inside the area, m: the variability of the built and green surface (housing/calculations/zonal.py)")
    dsmCells = models.IntegerField(null=True, blank=True, help_text="Surface-model cells the standard deviation is taken over")
    dsmSource = models.CharField(max_length=150, blank=True, help_text="Surface model the value comes from: provider, year and acquisition date (physicalEnv.DigitalSurfaceModel)")
    dsmMethod = models.CharField(max_length=150, blank=True, editable=False, help_text="Method of the surface-model statistic (zonal.DSM_METHOD)")
    geom = models.MultiPolygonField(srid=COORDINATE_SYSTEM, null=True, blank=True, help_text="Copy of the postcode area's geometry")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"WOZ {self.year} of {self.postcode6}: {self.avgWOZ_EUR}"

    def save(self, *args, **kwargs):
        self.postcode4 = self.postcode6[:4]
        self.woz_per_sqm = chain.woz_per_sqm(self.avgWOZ_EUR, self.meanArea_sqm)
        self.method = chain.WOZ_METHOD if self.woz_per_sqm is not None else ""
        self.last_updated = timezone.now()
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"postcode4", "woz_per_sqm", "method", "last_updated"}
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Postcode WOZ value"
        verbose_name_plural = "Postcode WOZ values"
        constraints = [models.UniqueConstraint(fields=["postcode6", "year"], name="unique_postcode_woz_year")]


class TenureIncome(models.Model):
    """
    CBS mean net housing cost and woonquote of all households, of owners and of tenants of a municipality and
    year (StatLine 85950NED "Woonlasten", all household types; catalog CBS_Housing_Costs). The implied annual disposable income of each group (chain.implied_income) is derived in
    save(); housing.HousingAffordability uses their ratios to split a neighborhood's median income between its
    renters and owners.
    """
    id = models.AutoField(primary_key=True)
    city = models.ForeignKey("administrative.City", verbose_name="City", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year of the CBS figures")
    allNetCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean net housing cost of all households, EUR/month (CBS NettoWoonlasten)")
    allWoonquote_pct = models.FloatField(null=True, blank=True, help_text="Mean woonquote of all households, % (CBS Woonquote)")
    ownerNetCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean net housing cost of owners, EUR/month")
    ownerWoonquote_pct = models.FloatField(null=True, blank=True, help_text="Mean woonquote of owners, %")
    renterNetCost_EUR = models.FloatField(null=True, blank=True, help_text="Mean net housing cost of tenants, EUR/month")
    renterWoonquote_pct = models.FloatField(null=True, blank=True, help_text="Mean woonquote of tenants, %")
    allIncome_EUR = models.FloatField(null=True, blank=True, editable=False, help_text="Implied annual disposable income of all households, EUR; derived")
    ownerIncome_EUR = models.FloatField(null=True, blank=True, editable=False, help_text="Implied annual disposable income of owners, EUR; derived")
    renterIncome_EUR = models.FloatField(null=True, blank=True, editable=False, help_text="Implied annual disposable income of tenants, EUR; derived")
    source = models.CharField(max_length=100, default="CBS 85950NED", help_text="Data provider")
    last_updated = models.DateTimeField(default=timezone.now)

    DERIVED = ("allIncome_EUR", "ownerIncome_EUR", "renterIncome_EUR", "last_updated")

    def save(self, *args, **kwargs):
        self.allIncome_EUR = chain.implied_income(self.allNetCost_EUR, self.allWoonquote_pct)
        self.ownerIncome_EUR = chain.implied_income(self.ownerNetCost_EUR, self.ownerWoonquote_pct)
        self.renterIncome_EUR = chain.implied_income(self.renterNetCost_EUR, self.renterWoonquote_pct)
        self.last_updated = timezone.now()
        # update_or_create() (the CBS importer) saves with update_fields = the imported columns only
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | set(self.DERIVED)
        super().save(*args, **kwargs)

    @classmethod
    def for_year(cls, city_id, year):
        """Record of `year`, else the closest earlier one, else the earliest later one (with the three incomes)."""
        records = cls.objects.filter(city_id=city_id, allIncome_EUR__isnull=False, ownerIncome_EUR__isnull=False,
                                     renterIncome_EUR__isnull=False)
        return records.filter(year__lte=year).order_by("-year").first() or records.order_by("year").first()

    def __str__(self):
        return f"Tenure income {self.year} for {self.city_id}"

    class Meta:
        verbose_name = "Tenure income"
        verbose_name_plural = "Tenure incomes"
        unique_together = ("city", "year")


class HousingAffordability(models.Model):
    id = models.AutoField(primary_key=True)
    neighborhood = models.ForeignKey("administrative.Neighborhood", verbose_name="Neighborhood", on_delete=models.DO_NOTHING)
    year = models.IntegerField(help_text="Year of the housing affordability data")
    medianIncome = models.FloatField(help_text="Annual household income in EUR: typed (median, gross) or imported from CBS (mean standardised disposable income, see incomeSource)")
    incomeSource = models.CharField(max_length=200, blank=True, help_text="Where medianIncome comes from (CBS table and measure); empty for a typed value")
    lowIncomeShare_pct = models.FloatField(null=True, blank=True, help_text="% of the neighborhood's households in the national 40 % with the lowest disposable income (CBS Kerncijfers, imported with the income)")
    highIncomeShare_pct = models.FloatField(null=True, blank=True, help_text="% of the neighborhood's households in the national 20 % with the highest disposable income (CBS Kerncijfers)")
    medianExpenditure = models.FloatField(null=True, blank=True, help_text="Median household expenditure in EUR") #TODO: check how to connect with the expenditure data from the water and electricity models
    medianRent = models.FloatField(null=True, blank=True, help_text="Median monthly rent in EUR (typed input; the rent the burden uses is rentUsed)")
    medianMortgage = models.FloatField(null=True, blank=True, help_text="Median monthly mortgage payment in EUR (typed input; the payment the burden uses is mortgageUsed)")
    medianHousePrice = models.FloatField(null=True, blank=True, help_text="Median house price in EUR; a typed value is kept, an empty one is filled with the CBS WOZ value (housePriceSource)")
    housePriceSource = models.CharField(max_length=100, blank=True, editable=False, help_text="Where medianHousePrice comes from when derived; empty for a typed value")
    medianDisposableIncome = models.FloatField(null=True, blank=True, help_text="Median disposable income in EUR")
    affordabilityIndex = models.FloatField(null=True, blank=True, help_text="Affordability index (median house price divided by median income)")
    affordabilityStressLevel = models.CharField(max_length=50, blank=True, choices=AFFORDABILITY_STRESS_LEVELS, help_text="Affordability stress level: derived in save() from the housing-cost burden and the neighborhood's socio-economic status; a typed value is kept only while the inputs are missing")
    housingCostBurden_pct = models.FloatField(null=True, blank=True, editable=False, help_text="Housing cost (tenure-weighted rent / mortgage plus water and energy, x 12) as % of the annual household income; derived")
    renterBurden_pct = models.FloatField(null=True, blank=True, editable=False, help_text="Rent as % of the renters' share of the median income (needs TenureIncome and a mortgage input); derived")
    ownerBurden_pct = models.FloatField(null=True, blank=True, editable=False, help_text="Mortgage payment as % of the owners' share of the median income; derived")
    burdenMethod = models.CharField(max_length=200, blank=True, editable=False, help_text="How housingCostBurden_pct was derived: blended, or split by tenure (chain.TENURE_BURDEN_METHOD); derived")
    rentUsed = models.FloatField(null=True, blank=True, editable=False, help_text="Monthly rent per household the burden used: the median of the neighborhood's stored rentals (at least chain.MIN_RENTALS_FOR_MEDIAN), else medianRent; derived")
    rentSource = models.CharField(max_length=100, blank=True, editable=False, help_text="Where rentUsed comes from; derived")
    mortgageUsed = models.FloatField(null=True, blank=True, editable=False, help_text="Monthly mortgage payment the burden used: annuity on chain.MORTGAGE_LTV x the house price at the DNB rate of the year, else medianMortgage; derived")
    mortgageRateUsed = models.FloatField(null=True, blank=True, editable=False, help_text="Mortgage rate (% per year) behind mortgageUsed; derived")
    mortgageSource = models.CharField(max_length=200, blank=True, editable=False, help_text="Where mortgageUsed comes from (chain.MORTGAGE_PAYMENT_METHOD with the rate year, or the typed input); derived")
    rentalShareUsed = models.FloatField(null=True, blank=True, editable=False, help_text="Share of rental dwellings (%) that weights rent against mortgage; derived")
    rentalShareSource = models.CharField(max_length=100, blank=True, editable=False, help_text="Where rentalShareUsed comes from: the neighborhood's own profile or the mean of the other profiles; derived")
    waterCostUsed_EUR_yr = models.FloatField(null=True, blank=True, editable=False, help_text="Yearly water bill of the mean household the burden used; derived")
    energyCostUsed_EUR_yr = models.FloatField(null=True, blank=True, editable=False, help_text="Yearly gas and electricity bill of the mean dwelling the burden used; derived")
    utilitySource = models.CharField(max_length=200, blank=True, editable=False, help_text="Tariffs behind waterCostUsed_EUR_yr and energyCostUsed_EUR_yr; derived")
    equivalenceUsed = models.FloatField(null=True, blank=True, editable=False, help_text="CBS equivalence factor that turned the standardised medianIncome into the household income of the burden (None: used as stored); derived")
    sesUsed = models.FloatField(null=True, blank=True, editable=False, help_text="CBS socio-economic status score used for the stress level (None: no social profile); derived")
    sesModifier = models.FloatField(null=True, blank=True, editable=False, help_text="Factor the SES score put on the cost burden; derived")
    stressMethod = models.CharField(max_length=100, blank=True, editable=False, help_text="Method and parameters that produced the stress level (housing/calculations/chain.py::STRESS_METHOD)")
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Housing Affordability {self.year} for {self.neighborhood}"

    def save(self, *args, **kwargs):
        """
        Derives the house price, the rent, the mortgage payment and the stress level.

        The stress level is the housing-cost burden (rent / mortgage weighted by
        the neighborhood's share of rental homes, over the median income) scaled
        by the CBS socio-economic status of its NeighborhoodSocialProfile
        (housing/calculations/chain.py, chain.affordability_burdens). Without a usable
        income or cost the stored level is kept.

        The rent is the median of the neighborhood's stored rentals (housing.Rentals: per household, like the income) when
        it has at least chain.MIN_RENTALS_FOR_MEDIAN of them, else the typed medianRent (chain.affordability_rent);
        which one is kept in rentUsed / rentSource.

        The mortgage payment is an annuity on chain.MORTGAGE_LTV x the house price (the typed medianHousePrice, else the
        neighborhood's CBS WOZ value) at the DNB new-business rate of the year (chain.median_mortgage; the dashboard's
        slider recomputes it without writing); without a price or a rate the typed medianMortgage is used. The weight of
        rent against mortgage is the share of rental dwellings of the neighborhood's social profile, else the mean of
        the other profiles (affordability.rental_share), never an assumed 50/50.

        The yearly water and gas/electricity bills of the mean household (affordability.water_bill, energy_bill) are
        added to the rent and the mortgage payment; a bill without inputs keeps its stored value. An imported
        (standardised) income is first scaled to the mean household (chain.burden_income).

        DAG edges: Income_Expenses -> Affordability_Stress
                   Water_Tariff_Afford -> Income_Expenses
                   Energy_Cost     -> Income_Expenses
                   Social_Profile  -> Affordability_Stress
                   Rent            -> Income_Expenses
                   Mortgage        -> Affordability_Stress
                   Property        -> Mortgage

        With the CBS incomes of renters and owners (TenureIncome) the median income is split between them and the
        burden is the rental-share-weighted mean of the renters' (rent) and the owners' (mortgage) burdens
        (chain.tenure_burdens), both kept in renterBurden_pct / ownerBurden_pct; without them (or without a mortgage)
        the blended burden is used.
        """
        from administrative.models import Neighborhood
        from .calculations import affordability

        if not self.medianHousePrice or self.housePriceSource:
            price, price_year = affordability.woz_price(self.neighborhood_id, self.year)
            if price:
                self.medianHousePrice, self.housePriceSource = price, f"{affordability.PRICE_FROM_WOZ} {price_year}"
            elif self.housePriceSource:    # a derived price whose WOZ value is gone is no longer supported
                self.medianHousePrice, self.housePriceSource = None, ""
        self.affordabilityIndex = self.medianHousePrice / self.medianIncome if self.medianHousePrice and self.medianIncome else None #TODO: check if this is the right way to calculate the affordability index, or if we should use median disposable income instead of median income
        self.medianDisposableIncome = self.medianIncome - self.medianExpenditure if self.medianExpenditure is not None else None
        profile = NeighborhoodSocialProfile.objects.filter(neighborhood_id=self.neighborhood_id).first()
        ses = profile.socioEconomicStatus if profile else None
        share, share_source = affordability.rental_share(self.neighborhood_id, profile)
        self.rentalShareUsed, self.rentalShareSource = share, share_source or ""
        rents = Rentals.objects.filter(property__building__neighborhood_id=self.neighborhood_id).values_list("monthlyRent", flat=True)
        self.rentUsed, rent_source = chain.affordability_rent(rents, self.medianRent)
        self.rentSource = rent_source or ""
        rate, rate_year = affordability.mortgage_rate(self.year)
        payment = chain.median_mortgage(self.medianHousePrice, rate)
        if payment is not None:
            self.mortgageUsed, self.mortgageRateUsed = payment, rate
            self.mortgageSource = f"{chain.MORTGAGE_PAYMENT_METHOD}; rate {rate_year}"
        else:
            typed = self.medianMortgage if self.medianMortgage and self.medianMortgage > 0 else None
            self.mortgageUsed, self.mortgageRateUsed = typed, None
            self.mortgageSource = "stored median mortgage payment (input)" if typed else ""
        # split by tenure where CBS has the incomes of renters and owners of the municipality
        hood = (Neighborhood.objects.filter(pk=self.neighborhood_id)
                .values("district__city_id", "avgHouseholdSize", "onePersonHouseholds_pct", "households",
                        "currentPopulation").first()) or {}
        city_id = hood.get("district__city_id")
        size = hood.get("avgHouseholdSize")
        if not size and hood.get("currentPopulation") and hood.get("households"):
            size = hood["currentPopulation"] / hood["households"]
        income, self.equivalenceUsed = chain.burden_income(self.medianIncome, self.incomeSource,
                                                           hood.get("onePersonHouseholds_pct"), size)
        factors = affordability.tenure_factors(city_id, self.year, share)
        water, water_source = affordability.water_bill(self.neighborhood_id, self.year)
        if water is not None:
            self.waterCostUsed_EUR_yr = round(water, 2)
        energy, energy_source = affordability.energy_bill(self.neighborhood_id, self.year)
        if energy is not None:
            self.energyCostUsed_EUR_yr = round(energy, 2)
        if water_source or energy_source:
            self.utilitySource = "; ".join(f"{k}: {v}" for k, v in (("water", water_source), ("energy", energy_source)) if v)
        result = chain.affordability_burdens(income, self.rentUsed, self.mortgageUsed, share, ses, factors,
                                             chain.monthly_utilities(self.waterCostUsed_EUR_yr, self.energyCostUsed_EUR_yr))
        self.renterBurden_pct = None if result["renter"] is None else round(result["renter"] * 100, 2)
        self.ownerBurden_pct = None if result["owner"] is None else round(result["owner"] * 100, 2)
        self.burdenMethod = chain.TENURE_BURDEN_METHOD if result["split"] else "blended: tenure-weighted rent / mortgage over the median income"
        if result["level"] is not None:
            self.housingCostBurden_pct = round(result["burden"] * 100, 2)
            self.sesUsed = ses
            self.sesModifier = chain.ses_modifier(ses)
            self.stressMethod = chain.STRESS_METHOD
            self.affordabilityStressLevel = result["level"]
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Housing Affordability"
        verbose_name_plural = "Housing Affordability Records"
        

class NeighborhoodSocialProfile(models.Model):
    """
    Social vulnerability context per neighborhood, from the
    Klimaateffectatlas WFS (RIVM/CBS indicators; importer catalog kea_*,
    docs/KEA_WFS_MAPPING.md). One row per neighborhood; each KEA layer fills
    its own columns. Context for the Income_Expenses / Affordability_Stress
    nodes of core/DAG.dot; stored inputs only, no DAG edge implemented.
    """
    id = models.AutoField(primary_key=True)
    neighborhood = models.OneToOneField("administrative.Neighborhood", verbose_name="Neighborhood", on_delete=models.DO_NOTHING, related_name="social_profile")
    rentalHousing_pct = models.FloatField(null=True, blank=True, help_text="Rental dwellings, % (KEA nl_percentage_huurwoningen_buurt)")
    socioEconomicStatus = models.FloatField(null=True, blank=True, help_text="CBS socio-economic status score (welvaart, opleiding, arbeid), standardised (KEA nl_sociaal_economische_status_buurt.ses_woa)")
    frailHealth_pct = models.FloatField(null=True, blank=True, help_text="Adults with frail health, % (RIVM, KEA nl_broze_gezondheid_buurt)")
    severeLoneliness_pct = models.FloatField(null=True, blank=True, help_text="Adults who are severely lonely, % (RIVM, KEA nl_sterk_eenzaam_buurt)")
    neighborhoodType = models.CharField(max_length=100, null=True, blank=True, help_text="Neighborhood type, e.g. 'Bloemkoolwijk' (KEA wijktypen_buurten.Wijktype1)")
    source = models.CharField(max_length=100, default="Klimaateffectatlas", help_text="Data provider")
    geom = models.MultiPolygonField(srid=COORDINATE_SYSTEM)
    last_updated = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Social profile {self.neighborhood_id}"

    class Meta:
        verbose_name = "Neighborhood Social Profile"
        verbose_name_plural = "Neighborhood Social Profiles"


class Household(models.Model):
    """
    The household of a dwelling: how many adults and children live in it (housing/calculations/households.py).

    There are no household records in the open data, so each dwelling (a Property with the BAG residential function) gets a
    seeded draw from its neighborhood's CBS share of one-person households and the municipality's mean size of the
    multi-person ones (chain.draw_households): one adult alone, or a couple with children. The draw is replaced when it runs
    again with the same or another seed; `method` and `seed` are stored with every row. The tenure is not stored here: a dwelling
    with a Rentals row is rented, one without is owner-occupied.

    DAG edges: Household_Size -> Property (composition within the city's mean), Social_Profile -> Affordability_Stress (per household)
    """
    id = models.AutoField(primary_key=True)
    dwelling = models.OneToOneField("builtup.Property", verbose_name="Dwelling", on_delete=models.CASCADE, related_name="household")
    adults = models.PositiveSmallIntegerField(help_text="Adults (and earners): 1 for a person alone, 2 for a couple")
    children = models.PositiveSmallIntegerField(default=0, help_text="Children in the household")
    incomeClass = models.CharField(max_length=10, blank=True, help_text="low (national bottom 40 %), middle or high (top 20 %) of the disposable household income: a seeded draw at the neighborhood's CBS shares; empty without them")
    seed = models.IntegerField(help_text="Seed of the composition draw")
    method = models.CharField(max_length=255, blank=True, help_text="chain.HOUSEHOLD_METHOD, with the one-person share and the multi-person size used")
    last_updated = models.DateTimeField(default=timezone.now)

    @property
    def persons(self):
        return self.adults + self.children

    def __str__(self):
        return f"Household of {self.dwelling_id}: {self.adults} adult(s), {self.children} child(ren)"

    class Meta:
        verbose_name = "Household"
        verbose_name_plural = "Households"


class IncomeClassMean(models.Model):
    """
    National mean standardised disposable income of a 10 % group (decile) of the private households of a year, CBS 83739NED
    "Welvaart van huishoudens; kerncijfers" (catalog CBS_Income_Classes). chain.class_means turns the ten deciles into the
    national low 40 % / middle 40 % / top 20 % classes the households of a neighborhood are spread over.
    """
    registry_hidden = True

    id = models.AutoField(primary_key=True)
    year = models.IntegerField(db_index=True)
    decile = models.PositiveSmallIntegerField(help_text="1 = the 10 % of the households with the lowest standardised income, 10 = the highest")
    meanIncome_EUR = models.FloatField(help_text="Mean standardised disposable income of the group, EUR a year (CBS publishes x 1 000 EUR)")
    source = models.CharField(max_length=100, default="CBS 83739NED", help_text="Data provider")
    last_updated = models.DateTimeField(default=timezone.now)

    @classmethod
    def latest_means(cls, year=None):
        """({decile: mean EUR}, year) of the newest year not after `year` (the newest when None) that has all ten deciles; ({}, None) without one."""
        rows = cls.objects.all() if year is None else cls.objects.filter(year__lte=year)
        by_year = {}
        for row in rows.order_by("year"):
            by_year.setdefault(row.year, {})[row.decile] = row.meanIncome_EUR
        full = [y for y, deciles in by_year.items() if len(deciles) == 10]
        return (by_year[max(full)], max(full)) if full else ({}, None)

    def __str__(self):
        return f"Income decile {self.decile} of {self.year}: {self.meanIncome_EUR}"

    class Meta:
        verbose_name = "Income class mean"
        verbose_name_plural = "Income class means"
        ordering = ["year", "decile"]
        unique_together = ("year", "decile")


class ResidentialPropertyManager(models.Manager):
    def get_queryset(self):
        # The property's own BAG function, not its building's: a shop under
        # flats sits in a 'mixed' building but is not a dwelling.
        return super().get_queryset().filter(usageFunction__contains=["Residential function"])


class ResidentialProperty(Property):
    """
    Proxy onto builtup.Property limited to dwellings (BAG woonfunctie), its
    own map layer in the housing catalog. Same table and save() as Property;
    the map's GeoJSON applies this manager's filter (mainMap/views.py::_manager_filter).
    """
    objects = ResidentialPropertyManager()

    class Meta:
        proxy = True
        verbose_name = "Residential Property"
        verbose_name_plural = "Residential Properties"


class PriceModel(models.Model):
    """
    One fit of the hedonic price model (housing/calculations/price_model.py): the
    log WOZ value per m2 of the PC6 postcode areas on their frozen accessibility
    per amenity category and mode (supermarket, train station, bus stop, ...),
    with controls and municipality fixed effects. Terms that duplicate another
    term (|r| or VIF too high) or have too little influence are screened out
    first (`screening`). The kept betas (`termBetas`) are the ones
    housing/calculations/chain.py::modelled_price_per_sqm applies to a dwelling's
    change in each term; every modelled price points to the fit it used
    (builtup.Property.priceModel).

    The result is an association across postcode areas (design `cross_section`):
    an upper bound for what one amenity does to a price, not a forecast. A
    within-neighborhood fit over time can sit beside it as another `design` once
    licensed listing data exists.

    DAG edges: Accessibility -> Property (the fitted betas).
    """
    registry_hidden = True
    DESIGN_CROSS_SECTION = "cross_section"
    SPATIAL_MODELS = [("ols", "OLS"), ("sem", "Spatial error (FGLS on the filtered data)")]

    design = models.CharField(max_length=30, default=DESIGN_CROSS_SECTION, help_text="cross_section (areas in one WOZ year); others reserved")
    spec = models.JSONField(default=dict, blank=True, help_text="Formula, controls kept and dropped, weights, fixed effects, cluster rule, libraries and their versions")
    coefficients = models.JSONField(default=dict, blank=True, help_text="{term: {coef, se, p}} of the stored fit, with controls")
    coefficientsNoControls = models.JSONField(default=dict, blank=True, help_text="Same, accessibility and fixed effects only")
    termBetas = models.JSONField(default=dict, blank=True, help_text="{'mode:category': beta} of the terms kept after the redundancy and influence screening, per unit of the term's score (0-100) in the stored form")
    prediction = models.JSONField(default=dict, blank=True, help_text="The one price equation of the whole city: intercept, term betas, control coefficients and means, municipality effects, smearing factor")
    screening = models.JSONField(default=dict, blank=True, help_text="Every candidate term with its status (kept, redundant, collinear, too little influence), reason and statistics")
    form = models.CharField(max_length=10, default="linear", help_text="Functional form of the scores in the equation: linear or log1p")
    r2 = models.FloatField(null=True, blank=True, help_text="Weighted R2 of the stored fit")
    n = models.IntegerField(help_text="Areas (rows) in the fit")
    wozYear = models.IntegerField(help_text="CBS table year of the WOZ values fitted")
    networkSnapshot = models.DateField(null=True, blank=True, help_text="Network snapshot of the frozen baselines")
    accessMethod = models.CharField(max_length=60, blank=True, help_text="Accessibility method stamp of the baselines (builtup chain.METHOD_STAMP)")
    spatialModel = models.CharField(max_length=10, choices=SPATIAL_MODELS, default="ols", help_text="The model the stored betas come from")
    moransI = models.FloatField(null=True, blank=True, help_text="Moran's I of the OLS residuals (queen contiguity of the postcode areas)")
    moransP = models.FloatField(null=True, blank=True, help_text="Pseudo p-value of that Moran's I (permutations, fixed seed)")
    moransISem = models.FloatField(null=True, blank=True, help_text="Moran's I of the spatial-error residuals, when that model was fitted")
    moransPSem = models.FloatField(null=True, blank=True)
    spatialLambda = models.FloatField(null=True, blank=True, help_text="Spatial-error coefficient (ML), when fitted")
    diagnosticPassed = models.BooleanField(default=False, help_text="The stored model's residuals show no significant spatial autocorrelation")
    permutations = models.IntegerField(default=0)
    seed = models.IntegerField(default=0, help_text="Seed of the permutation test and of the cross-validation folds")
    formComparison = models.JSONField(default=dict, blank=True, help_text="{form: {aic, cv_r2}} for linear, log1p and the spline diagnostic, and whether the spline departs from the stored form")
    method = models.CharField(max_length=255, blank=True, help_text="Method and label of the fit (chain.PRICE_METHOD + chain.PRICE_LABEL)")
    isActive = models.BooleanField(default=False, help_text="The fit the receiver and the dashboard use (one at a time)")
    createdAt = models.DateTimeField(default=timezone.now)

    @classmethod
    def active(cls):
        """The fit in use: the newest active one, None before the first fit."""
        return cls.objects.filter(isActive=True).order_by("-pk").first()

    @property
    def betas(self):
        return dict(self.termBetas or {})

    @property
    def predictor(self):
        """The equation chain.modelled_price_per_sqm applies; empty for a fit made before it was stored."""
        return {**(self.prediction or {}), "form": self.form} if self.prediction else {}

    def __str__(self):
        return f"Price model {self.pk} (WOZ {self.wozYear}, n={self.n}, {self.spatialModel}, {self.form})"

    class Meta:
        verbose_name = "Price model"
        verbose_name_plural = "Price models"
