from unittest import mock

from django.conf import settings
from django.contrib.gis.geos import LineString, MultiLineString, MultiPoint, Point
from django.core.exceptions import ValidationError
from django.db import models
from django.test import SimpleTestCase, TestCase

from administrative.models import City, Province
from builtup.models import Property
from Energy.models import EnergyTariff
from housing.models import Rentals
from physicalEnv.models import EnvironmentalCosts
from watersupply.models import (
    AreaAffectedDrought, AvailableFreshWater, ConsumptionCapita, ExtractionWater,
    ImportedWater, NonRevenueWater, OPEX, PipeNetwork, SupplySecurity, TotalWaterDemand,
    TotalWaterProduction,
)
from watersupply.calculations.indicators import calculate_nrw

from .factories import (
    make_city, make_consumption_capita, make_district, make_neighborhood, make_polygon,
    make_province, make_users_location,
)


# These tests pin the population -> demand plumbing with residential demand only;
# the small business factor has its own tests (test_small_business_demand.py).
_factor_patch = mock.patch("watersupply.calculations.chain.SMALL_BUSINESS_DEMAND_FACTOR", 1.0)


def setUpModule():
    _factor_patch.start()


def tearDownModule():
    _factor_patch.stop()


RD = settings.COORDINATE_SYSTEM
X, Y = 257000.0, 470000.0  # centre of the factory polygon (inside every factory geometry)


def make_source(**kwargs):
    defaults = dict(
        SourceName="Test source", geom=make_polygon(),
        infiltrationRate_cm_h=1.0, infiltrationDepth_cm=10.0,
        totalQuantity_Mm3=100.0, yield_Mm3_year=10.0,
    )
    defaults.update(kwargs)
    return AvailableFreshWater.objects.create(**defaults)


def make_tariff(year=2024, variable=0.20, tax=0.10, **kwargs):
    """A consumer tariff whose pump price (contract price + energy tax) is variable + tax EUR/kWh."""
    defaults = dict(
        year=year, gasTransport_EUR_yr=0, gasFixed_EUR_yr=0, gasVariable_EUR_m3=0, gasTax_EUR_m3=0,
        elecTransport_EUR_yr=0, elecFixed_EUR_yr=0, elecVariable_EUR_kWh=variable, elecTax_EUR_kWh=tax,
        taxReduction_EUR_yr=0)
    defaults.update(kwargs)
    return EnergyTariff.objects.create(**defaults)


def make_well(**kwargs):
    defaults = dict(
        geom=Point(X, Y, srid=RD), stationName="Well 1",
        pumpflow_m3_s=0.1, pumpMaxFlow_m3_s=0.2, OperationTime_h_day=10.0,
        depth_m=50.0, pumpEfficiency=70.0, pumpEnergyRate_kWh_h=50.0,
        pumpEmmissionFactor_kg_CO2_kWh=0.4,
        labor_EUR_m3=0.01, energy_EUR_m3=0.01, chemicals_EUR_m3=0.01, tax_EUR_m3=0.01,
        current_extraction_Mm3_yr=1.0,
    )
    defaults.update(kwargs)
    return ExtractionWater.objects.create(**defaults)


class ProvinceSaveTests(TestCase):
    def test_new_province_without_population_saves(self):
        province = make_province()  # used to raise TypeError (None division)
        self.assertEqual(province.currentPopulation, 0)
        self.assertAlmostEqual(province.area_km2, 1.0, places=3)

    def test_population_defaults_to_sum_of_cities(self):
        province = make_province()
        make_city(province=province, currentPopulation=100)
        make_city(province=province, currentPopulation=250, cityName="Other")
        province.currentPopulation = None
        province.save()
        self.assertEqual(province.currentPopulation, 350)


class ConsumptionAndDemandTests(TestCase):
    def test_total_consumption_is_calculated(self):
        city = make_city(currentPopulation=10000)
        cc = make_consumption_capita(city=city, consumption_capita_L_d=120.0)
        self.assertAlmostEqual(cc.total_consumption_m3_yr, 120 / 1000 * 10000 * 365)

    def test_demand_is_in_million_m3(self):
        city = make_city(currentPopulation=10000)
        make_consumption_capita(city=city, year=2024, consumption_capita_L_d=120.0)
        demand = TotalWaterDemand.objects.create(city=city, year=2024, demandDay=0)
        self.assertAlmostEqual(demand.demandDay, 10000 * 120 / 1e9)  # Mm3/day
        self.assertAlmostEqual(demand.demandYR, demand.demandDay * 365)

    def test_demand_without_consumption_record_is_a_validation_error(self):
        city = make_city()
        with self.assertRaises(ValidationError):
            TotalWaterDemand.objects.create(city=city, year=2024, demandDay=0)

    def test_population_cascade_refreshes_consumption_and_demand(self):
        """Neighborhood -> District -> City uses update(); the custom signal must still reach water."""
        city = make_city(currentPopulation=10000)
        cc = make_consumption_capita(city=city, year=2024, consumption_capita_L_d=120.0)
        demand = TotalWaterDemand.objects.create(city=city, year=2024, demandDay=0)

        make_neighborhood(city=city, currentPopulation=1200)

        city.refresh_from_db()
        self.assertEqual(city.currentPopulation, 1200)
        cc.refresh_from_db()
        demand.refresh_from_db()
        self.assertAlmostEqual(cc.total_consumption_m3_yr, 120 / 1000 * 1200 * 365)
        self.assertAlmostEqual(demand.demandDay, 1200 * 120 / 1e9)

    def test_changing_consumption_refreshes_demand(self):
        city = make_city(currentPopulation=10000)
        cc = make_consumption_capita(city=city, year=2024, consumption_capita_L_d=120.0)
        demand = TotalWaterDemand.objects.create(city=city, year=2024, demandDay=0)
        cc.consumption_capita_L_d = 200.0
        cc.save()
        demand.refresh_from_db()
        self.assertAlmostEqual(demand.demandDay, 10000 * 200 / 1e9)


class SupplySecurityTests(TestCase):
    def test_supply_security_follows_demand_and_production(self):
        city = make_city(currentPopulation=10000)
        make_consumption_capita(city=city, year=2024, consumption_capita_L_d=120.0)  # 1200 m3/d
        TotalWaterDemand.objects.create(city=city, year=2024, demandDay=0)
        security = SupplySecurity.objects.create(
            city=city, year=2024, supply_security_pct=0, security_goal_pct=90, service_time_hours=0)
        self.assertEqual(security.supply_security_pct, 0)  # no production yet: values are kept

        ImportedWater.objects.create(sourceName="Imp", quantity_m3_d=600, price_EUR_m3=1.0)

        security.refresh_from_db()
        self.assertAlmostEqual(security.supply_security_pct, 50.0)
        self.assertAlmostEqual(security.service_time_hours, 12.0)

    def test_full_service_when_production_covers_demand(self):
        city = make_city(currentPopulation=10000)
        make_consumption_capita(city=city, year=2024, consumption_capita_L_d=120.0)
        TotalWaterDemand.objects.create(city=city, year=2024, demandDay=0)
        ImportedWater.objects.create(sourceName="Imp", quantity_m3_d=2400, price_EUR_m3=1.0)
        security = SupplySecurity.objects.create(
            city=city, year=2024, supply_security_pct=0, security_goal_pct=90, service_time_hours=0)
        self.assertAlmostEqual(security.supply_security_pct, 200.0)
        self.assertEqual(security.service_time_hours, 24)


class ExtractionAndProductionTests(TestCase):
    def setUp(self):
        self.source = make_source()
        EnvironmentalCosts.objects.create(price_EUR_kg_CO2=0.05, price_EUR_droughtDamage_m3=0.02)

    def test_extraction_derives_source_emissions_and_costs(self):
        well = make_well()
        self.assertEqual(well.source, self.source)  # assigned from location
        self.assertAlmostEqual(well.pumpEmissionRate_kg_CO2_h, 20.0)
        self.assertAlmostEqual(well.pumpEmission_day_kg_CO2, 200.0)
        self.assertAlmostEqual(well.pumpEmission_year_kg_CO2, 73000.0)
        self.assertAlmostEqual(well.opex_EUR_m3, 0.04)
        self.assertAlmostEqual(well.co2_cost_EUR_m3, 200.0 / (0.1 * 10 * 3600) * 0.05)
        self.assertAlmostEqual(well.drought_damage_EUR_m3, 0.02)

    def test_negative_pump_flow_is_stored_as_its_magnitude(self):
        well = make_well(pumpflow_m3_s=-0.1, pumpMaxFlow_m3_s=-0.2)
        well.refresh_from_db()
        self.assertAlmostEqual(well.pumpflow_m3_s, 0.1)
        self.assertAlmostEqual(well.pumpMaxFlow_m3_s, 0.2)

    def test_explicit_source_is_not_overridden(self):
        other = make_source(SourceName="Elsewhere", geom=make_polygon(x=300000.0, y=400000.0))
        well = make_well(source=other)
        self.assertEqual(well.source, other)

    def test_extraction_outside_any_source_is_a_validation_error(self):
        with self.assertRaises(ValidationError):
            make_well(geom=Point(1000.0, 1000.0, srid=RD))

    def test_production_uses_3600_seconds_per_hour_and_default_price(self):
        make_well(current_extraction_Mm3_yr=None)  # flow x hours path
        production = TotalWaterProduction.objects.create(year=2024, productionDay=0)
        production.source.add(self.source)  # m2m signal recalculates

        production.refresh_from_db()
        self.assertAlmostEqual(production.productionDay, 0.1 * 10 * 3600 / 1e6)  # Mm3/day
        self.assertAlmostEqual(production.productionYR, production.productionDay * 365)
        self.assertAlmostEqual(production.costDay, 50 * 10 * TotalWaterProduction.DEFAULT_ELECTRICITY_EUR_KWH)

    def test_production_uses_the_tariff_electricity_price(self):
        make_tariff(2024)   # 0.20 + 0.10 EUR/kWh
        make_well()
        production = TotalWaterProduction.objects.create(year=2024, productionDay=0)
        production.source.add(self.source)
        production.refresh_from_db()
        self.assertAlmostEqual(production.costDay, 50 * 10 * 0.30)

    def test_new_well_updates_existing_production(self):
        production = TotalWaterProduction.objects.create(year=2024, productionDay=0)
        production.source.add(self.source)
        production.refresh_from_db()
        self.assertEqual(production.productionDay, 0)

        make_well(current_extraction_Mm3_yr=None)  # flow x hours path
        production.refresh_from_db()
        self.assertAlmostEqual(production.productionDay, 0.0036)

    def test_inactive_wells_are_excluded(self):
        make_well(is_active=False)
        production = TotalWaterProduction.objects.create(year=2024, productionDay=0)
        production.source.add(self.source)
        production.refresh_from_db()
        self.assertEqual(production.productionDay, 0)

    def test_imported_water_is_added_when_flagged(self):
        imported = ImportedWater.objects.create(sourceName="Imp", quantity_m3_d=1000, price_EUR_m3=2.0)
        production = TotalWaterProduction.objects.create(year=2024, productionDay=0, imported_boolean=True)
        production.source_imported.add(imported)
        production.refresh_from_db()
        self.assertAlmostEqual(production.productionDay, 1000 / 1e6)
        self.assertAlmostEqual(production.costDay, 1000 * 2.0)


# Factory well: opex 0.04 EUR/m3 of which energy 0.01, 1 Mm3/yr, pump 50 kWh/h x 10 h/day
WELL_NON_ENERGY_EUR = 0.03 * 1e6
WELL_KWH_YR = 50 * 10 * 365


class OpexTests(TestCase):
    def setUp(self):
        self.source = make_source()

    def test_opex_is_calculated_from_extraction(self):
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        self.assertEqual(opex.totalOPEX_EUR, 0)  # no cost data: supplied values kept

        make_well()
        opex.refresh_from_db()
        expected = WELL_NON_ENERGY_EUR + WELL_KWH_YR * TotalWaterProduction.DEFAULT_ELECTRICITY_EUR_KWH
        self.assertAlmostEqual(opex.totalOPEX_EUR, expected)
        self.assertAlmostEqual(opex.UnitaryOPEX_EUR_m3, expected / 1e6)

    def test_well_without_pump_energy_keeps_its_opex_per_m3(self):
        make_well(pumpEnergyRate_kWh_h=None)
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        self.assertAlmostEqual(opex.totalOPEX_EUR, 0.04 * 1e6)

    def test_energy_is_priced_with_the_tariff_of_the_year(self):
        """DAG edge: Energy_Consumption -> OPEX."""
        make_tariff(2024)
        make_tariff(2023, variable=0.90, tax=0.09)   # another year: not used
        make_well()
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        self.assertAlmostEqual(opex.totalOPEX_EUR, WELL_NON_ENERGY_EUR + WELL_KWH_YR * 0.30)

    def test_nearest_earlier_tariff_prices_a_year_without_one(self):
        make_tariff(2022)   # no CPI stored: the price is kept as observed
        make_well()
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        self.assertAlmostEqual(opex.totalOPEX_EUR, WELL_NON_ENERGY_EUR + WELL_KWH_YR * 0.30)

    def test_price_change_refreshes_opex_of_that_year(self):
        make_well()
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        other = OPEX.objects.create(year=2023, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        before = other.totalOPEX_EUR

        price = make_tariff(2024)
        make_tariff(2023, variable=0.50, tax=0.0)   # the year 2023 has its own tariff: it prices 2023 only
        opex.refresh_from_db()
        other.refresh_from_db()
        self.assertAlmostEqual(opex.totalOPEX_EUR, WELL_NON_ENERGY_EUR + WELL_KWH_YR * 0.30)
        self.assertAlmostEqual(other.totalOPEX_EUR, WELL_NON_ENERGY_EUR + WELL_KWH_YR * 0.50)
        self.assertNotAlmostEqual(other.totalOPEX_EUR, before)

        price.delete()   # 2024 is then priced from the nearest earlier tariff (2023)
        opex.refresh_from_db()
        self.assertAlmostEqual(opex.totalOPEX_EUR, WELL_NON_ENERGY_EUR + WELL_KWH_YR * 0.50)

    def test_price_change_refreshes_production_of_that_year(self):
        """DAG edge: Energy_Cost -> Total_Water_Prod."""
        make_well()
        production = TotalWaterProduction.objects.create(year=2024, productionDay=0)
        production.source.add(self.source)
        make_tariff(2024)
        production.refresh_from_db()
        self.assertAlmostEqual(production.costDay, 50 * 10 * 0.30)

    def test_tariff_prices_the_pump_energy_of_the_well(self):
        """DAG edge: Energy_Cost -> Energy_Consumption (energy_EUR_m3 = rate x hours x price / volume)."""
        make_well(costYear=2024, current_extraction_Mm3_yr=None, demand_extraction_Mm3_yr=None)
        make_tariff(2024)
        well = ExtractionWater.objects.get()
        volume = 0.1 * 10 * 3600                       # m3/day from the pump flow x hours
        self.assertAlmostEqual(well.energy_EUR_m3, 50 * 10 * 0.30 / volume)
        # the non-energy part of opex_EUR_m3 (0.03) does not move with the price
        self.assertAlmostEqual(well.opex_EUR_m3 - well.energy_EUR_m3, 0.03)
        make_tariff(2025, variable=0.40, tax=0.10)
        self.assertAlmostEqual(ExtractionWater.objects.get().energy_EUR_m3, 50 * 10 * 0.30 / volume)  # costYear 2024

    def test_well_keeps_its_stored_energy_cost_without_a_tariff(self):
        well = make_well()
        well.save()
        self.assertEqual(ExtractionWater.objects.get().energy_EUR_m3, 0.01)

    def test_deleting_the_tariff_returns_to_the_default_price(self):
        make_well()
        tariff = make_tariff(2024)
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        tariff.delete()
        opex.refresh_from_db()
        self.assertAlmostEqual(
            opex.totalOPEX_EUR, WELL_NON_ENERGY_EUR + WELL_KWH_YR * TotalWaterProduction.DEFAULT_ELECTRICITY_EUR_KWH)

    def test_tariff_import_inside_a_deferral_refreshes_once(self):
        from watersupply import signals
        from watersupply.signals import deferred_water_refresh

        make_well()
        OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        with mock.patch.object(signals, "_refresh_electricity_prices",
                               wraps=signals._refresh_electricity_prices) as refresh:
            with deferred_water_refresh():
                for year in (2022, 2023, 2024):
                    make_tariff(year)
                self.assertEqual(refresh.call_count, 3)        # each save queues its year ...
        self.assertEqual(refresh.call_count, 4)                # ... and the block end runs it once
        self.assertEqual(set(refresh.call_args.args[0]), {2022, 2023, 2024})

    def test_imported_water_and_treatment_are_included(self):
        from watersupply.models import WaterTreatment
        make_well()
        ImportedWater.objects.create(sourceName="Imp", quantity_m3_d=1000, price_EUR_m3=2.0)
        WaterTreatment.objects.create(
            year=2024, UnitaryOPEX_EUR_m3=0.10, treatment_efficiency=98.0,
            samplesWaterQuality_OK=9, samplesWaterQualityTaken=10,
            acceptanceRate=90.0, geom=MultiPoint(Point(X, Y), srid=RD))
        opex = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)

        volume = 1e6 + 1000 * 365                      # extraction + imported, m3/yr
        expected = (WELL_NON_ENERGY_EUR + WELL_KWH_YR * TotalWaterProduction.DEFAULT_ELECTRICITY_EUR_KWH
                    + 1000 * 365 * 2.0 + 0.10 * volume)
        self.assertAlmostEqual(opex.totalOPEX_EUR, expected)
        self.assertAlmostEqual(opex.UnitaryOPEX_EUR_m3, expected / volume)

    def test_only_the_latest_year_is_refreshed_by_a_state_change(self):
        old = OPEX.objects.create(year=2020, UnitaryOPEX_EUR_m3=1.0, totalOPEX_EUR=1.0)
        new = OPEX.objects.create(year=2024, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        make_well(pumpEnergyRate_kWh_h=None)
        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual(old.totalOPEX_EUR, 1.0)              # historical snapshot untouched
        self.assertAlmostEqual(new.totalOPEX_EUR, 0.04 * 1e6)


class EnergyCostEquationTests(SimpleTestCase):
    def test_kwh_per_day_times_year_times_price(self):
        from watersupply.calculations.chain import energy_cost_EUR_yr
        self.assertAlmostEqual(energy_cost_EUR_yr(500, 0.15), 500 * 365 * 0.15)


def make_pipe(length_m=2000.0, x0=X, **kwargs):
    line = LineString((x0, Y), (x0 + length_m, Y), srid=RD)
    return PipeNetwork.objects.create(geom=MultiLineString(line, srid=RD), length_km=0, **kwargs)


class NonRevenueWaterTests(TestCase):
    def setUp(self):
        self.pipe = make_pipe()

    def _loss(self, code, quantity, unavoidable_pct, pipe=None):
        if pipe is None and code in NonRevenueWater.REAL_CHOICES:
            pipe = self.pipe
        return NonRevenueWater.objects.create(
            year=2024, specificLoss=code, loss_Quantity_m3=quantity,
            WaterCost_EUR_day=quantity * 0.5, UnavoidableLossses_PCT=unavoidable_pct, pipe=pipe)

    def test_real_loss_requires_a_pipe(self):
        loss = NonRevenueWater(year=2024, type=NonRevenueWater.LossesTypes.Real, specificLoss='LP',
                               loss_Quantity_m3=100, WaterCost_EUR_day=50, UnavoidableLossses_PCT=25)
        with self.assertRaises(ValidationError) as ctx:
            loss.full_clean()
        self.assertIn('pipe', ctx.exception.message_dict)
        loss.pipe = self.pipe
        loss.full_clean()

    def test_apparent_loss_cannot_have_a_pipe(self):
        loss = NonRevenueWater(year=2024, specificLoss='CM', loss_Quantity_m3=100,
                               WaterCost_EUR_day=50, UnavoidableLossses_PCT=25, pipe=self.pipe)
        with self.assertRaises(ValidationError) as ctx:
            loss.full_clean()
        self.assertIn('pipe', ctx.exception.message_dict)

    def test_nrw_breaks_real_losses_down_by_pipe(self):
        short = make_pipe(length_m=500.0)
        self._loss('LP', 100, 25)                # 100 m³/d on the 2 km pipe
        self._loss('LM', 60, 25)                 # +60 on the same pipe
        self._loss('LS', 200, 25, pipe=short)    # 200 m³/d on the 0.5 km pipe
        self._loss('CM', 999, 25)                # apparent: not on any pipe
        by_pipe = calculate_nrw(2024)['real_losses_by_pipe']
        self.assertEqual([row['pipe_id'] for row in by_pipe], [short.pk, self.pipe.pk])
        self.assertAlmostEqual(by_pipe[0]['loss_m3_km_d'], 400.0)
        self.assertAlmostEqual(by_pipe[1]['loss_m3_d'], 160.0)
        self.assertAlmostEqual(by_pipe[1]['loss_m3_km_d'], 80.0)

    def test_nrw_is_filtered_by_admin_unit(self):
        far_x = X + 10000
        city = make_city()
        far_city = make_city(province=city.province, cityName="Far", geom=make_polygon(x=far_x))
        make_users_location(make_neighborhood(city=city), usersTotal=300)
        far_district = make_district(city=far_city, geom=make_polygon(x=far_x))
        make_users_location(make_neighborhood(district=far_district, geom=make_polygon(x=far_x)),
                            usersTotal=700)
        far_pipe = make_pipe(x0=far_x)

        self._loss('LP', 100, 25)                   # self.pipe: 500 of its 2000 m inside `city`
        self._loss('LP', 300, 50, pipe=far_pipe)    # inside `far_city`
        self._loss('CM', 1000, 25)                  # apparent, split by users

        nrw = calculate_nrw(2024, city)
        self.assertAlmostEqual(nrw['real_losses_m3_d'], 25)   # 100 x 0.25
        self.assertIsNone(nrw['ili'])               # no coverage record: no connections (test_leakage_index)
        self.assertAlmostEqual(nrw['apparent_share'], 0.3)
        self.assertAlmostEqual(nrw['apparent_losses_m3_d'], 300)
        [row] = nrw['real_losses_by_pipe']
        self.assertEqual(row['pipe_id'], self.pipe.pk)
        self.assertAlmostEqual(row['share'], 0.25)
        self.assertAlmostEqual(row['loss_m3_km_d'], 50)       # 100 m³/d over the whole 2 km

        network = calculate_nrw(2024)
        self.assertEqual(network['real_losses_m3_d'], 400)
        self.assertEqual(network['apparent_losses_m3_d'], 1000)
        self.assertIsNone(network['ili'])           # no connections: no UARL

    def test_leak_on_a_pipe_crossing_units_is_split_not_duplicated(self):
        # Two adjacent 1 km squares: west [X-500, X+500], east [X+500, X+1500]
        west = make_city()
        east = make_city(province=west.province, cityName="East", geom=make_polygon(x=X + 1000))
        crossing = make_pipe(length_m=1000.0, x0=X)    # 500 m in each city
        self._loss('LP', 120, 25, pipe=crossing)
        west_loss = calculate_nrw(2024, west)['real_losses_m3_d']
        east_loss = calculate_nrw(2024, east)['real_losses_m3_d']
        self.assertAlmostEqual(west_loss, 60)
        self.assertAlmostEqual(east_loss, 60)
        self.assertAlmostEqual(west_loss + east_loss, calculate_nrw(2024)['real_losses_m3_d'])

    def test_apparent_losses_unallocated_without_user_counts(self):
        self._loss('CM', 1000, 25)
        nrw = calculate_nrw(2024, make_city())
        self.assertIsNone(nrw['apparent_share'])
        self.assertEqual(nrw['apparent_losses_m3_d'], 0)

    def test_random_real_event_is_placed_on_a_pipe(self):
        with mock.patch('random.choice', return_value='LP'):
            event = NonRevenueWater.generate_random_event(2024)
        self.assertEqual(event.pipe, self.pipe)


class AreaAffectedDroughtTests(TestCase):
    def test_area_and_province_are_derived_from_geometry(self):
        province = make_province()
        area = AreaAffectedDrought.objects.create(geom=make_polygon(), areaName="Dry", year=2024, areaAffected_km2=0)
        self.assertAlmostEqual(area.areaAffected_km2, 1.0, places=3)
        self.assertEqual(area.Province, province)


class RentalsTests(TestCase):
    def test_price_to_rent_uses_sale_price_then_listing_price(self):
        # Property.save() cannot build a full fixture here, so only Model.save is stubbed.
        with mock.patch.object(models.Model, 'save'):
            rental = Rentals(monthlyRent=1000.0, property=Property(salePrice_EUR=240000.0))
            rental.save()
            self.assertEqual(rental.annualRent, 12000.0)
            self.assertEqual(rental.priceToRentRatio, 20.0)

            rental = Rentals(monthlyRent=1000.0, property=Property(listingPrice_EUR=120000.0))
            rental.save()
            self.assertEqual(rental.priceToRentRatio, 10.0)
