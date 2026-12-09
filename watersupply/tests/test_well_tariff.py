"""
DAG edge OPEX -> Water_Tariff_Afford (the tariff fallback of the Population panel):
the cost of a m3 from the wells = labor + energy + chemicals + tax + CO2 +
drought damage + CAPEX, averaged with the wells' volumes as weights.
"""
from django.test import SimpleTestCase, TestCase

from mainMap.views_population import _water_inputs
from watersupply.calculations import chain, extraction
from watersupply.models import ExtractionWater, MeteredResidential

from .factories import make_city, make_consumption_capita, make_neighborhood, make_users_location
from .test_water_chain import make_source, make_well


class WellCostEquationTests(SimpleTestCase):
    def test_sum_of_all_the_parts(self):
        self.assertAlmostEqual(chain.well_cost_EUR_m3(0.10, 0.05, 0.02, 0.01, 0.03, 0.02, 0.17), 0.40)

    def test_optional_parts_are_zero_when_missing(self):
        self.assertAlmostEqual(chain.well_cost_EUR_m3(0.10, 0.05, 0.02, 0.01, None, None, None), 0.18)

    def test_none_until_the_four_opex_parts_are_known(self):
        self.assertIsNone(chain.well_cost_EUR_m3(None, 0.05, 0.02, 0.01, 0.03, 0.02, 0.17))
        self.assertIsNone(chain.well_cost_EUR_m3(0.10, 0.05, 0.02, None, 0.03, 0.02, 0.17))
        self.assertIsNone(chain.well_cost_EUR_m3(None, None, None, None, None, None, 0.14))

    def test_pump_energy_pinned(self):
        # 50 kWh/h x 10 h x 0.2 EUR/kWh = 100 EUR over 2000 m3
        self.assertAlmostEqual(chain.pump_energy_EUR_m3(50.0, 10.0, 2000.0, 0.2), 0.05)
        self.assertIsNone(chain.pump_energy_EUR_m3(50.0, 10.0, 0, 0.2))

    def test_default_capex_by_year(self):
        self.assertIsNone(chain.default_capex_EUR_m3(2024))
        self.assertEqual(chain.default_capex_EUR_m3(2025), 0.140)
        self.assertEqual(chain.default_capex_EUR_m3(2030), 0.140)

    def test_volume_weighted_mean(self):
        self.assertAlmostEqual(chain.volume_weighted_mean([(1.0, 300.0), (0.5, 100.0), (None, 50.0)]), 0.875)
        self.assertIsNone(chain.volume_weighted_mean([]))


class WellTariffTests(TestCase):
    def setUp(self):
        self.source = make_source()
        self.city = make_city()
        self.hood = make_neighborhood(city=self.city)
        make_consumption_capita(city=self.city, year=2025, consumption_capita_L_d=100.0)

    def _well(self, **kw):
        defaults = dict(source=self.source, pumpEnergyRate_kWh_h=None, labor_EUR_m3=0.10,
                        energy_EUR_m3=0.05, chemicals_EUR_m3=0.02, tax_EUR_m3=0.01,
                        co2_cost_EUR_m3=0.03, drought_damage_EUR_m3=0.02, capex_EUR_m3=0.17,
                        current_extraction_Mm3_yr=1.0)
        defaults.update(kw)
        return make_well(**defaults)

    def test_one_well_tariff_is_its_full_cost(self):
        self._well()
        self.assertAlmostEqual(extraction.tariff_EUR_m3(2025), 0.40)

    def test_a_well_without_capex_takes_the_default_of_the_year(self):
        self._well(capex_EUR_m3=None)
        self.assertAlmostEqual(extraction.tariff_EUR_m3(2025), 0.40 - 0.17 + 0.14)
        self.assertAlmostEqual(extraction.tariff_EUR_m3(2024), 0.40 - 0.17)   # no default before 2025

    def test_capex_alone_is_no_tariff(self):
        self._well(labor_EUR_m3=None, energy_EUR_m3=None, chemicals_EUR_m3=None, tax_EUR_m3=None,
                   capex_EUR_m3=None)
        self.assertIsNone(extraction.tariff_EUR_m3(2025))

    def test_one_well_without_costs_withholds_the_tariff(self):
        self._well()
        self._well(stationName="W2", labor_EUR_m3=None)
        self.assertIsNone(extraction.tariff_EUR_m3(2025))

    def test_wells_are_weighted_by_volume(self):
        self._well(current_extraction_Mm3_yr=3.0)
        self._well(stationName="W2", labor_EUR_m3=0.50, current_extraction_Mm3_yr=1.0)
        self.assertAlmostEqual(extraction.tariff_EUR_m3(2025), (0.40 * 3 + 0.80 * 1) / 4)

    def test_energy_is_derived_from_the_pump_when_it_has_data(self):
        well = self._well(pumpEnergyRate_kWh_h=50.0, OperationTime_h_day=10.0, pumpflow_m3_s=0.1)
        volume = 1.0e6 / 365
        derived = 50.0 * 10.0 * 0.15 / volume          # default price 0.15 EUR/kWh without a record
        self.assertAlmostEqual(extraction.well_cost_EUR_m3(well, 2025), 0.40 - 0.05 + derived)

    def test_panel_uses_the_wells_without_a_meter_tariff_and_the_meters_with_one(self):
        self._well()
        consumption, tariff, year = _water_inputs(self.city, [self.hood.pk], 2025)
        self.assertEqual((consumption, year), (100.0, 2025))
        self.assertAlmostEqual(tariff, 0.40)
        MeteredResidential.objects.create(
            userLocation=make_users_location(neighborhood=self.hood), installed_meters=10, functional_meters=10,
            collected_meters=10, userTariff_EUR_m3=1.25, userAffordability_PCT=3.0)
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2025)[1], 1.25)

    def test_meter_tariff_is_inflated_from_its_tariff_year(self):
        from Energy.models import ConsumerPriceIndex

        for year, index in ((2023, 100.0), (2024, 110.0)):
            ConsumerPriceIndex.objects.create(year=year, index=index)
        MeteredResidential.objects.create(
            userLocation=make_users_location(neighborhood=self.hood), installed_meters=10, functional_meters=10,
            collected_meters=10, userTariff_EUR_m3=1.25, userAffordability_PCT=3.0)   # tariffYear defaults to 2023
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2023)[1], 1.25)
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2024)[1], 1.375)
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2025)[1], 1.375 * 1.02)

    def test_well_cost_tariff_is_inflated_from_2023(self):
        from Energy.models import ConsumerPriceIndex

        for year, index in ((2023, 100.0), (2024, 110.0)):
            ConsumerPriceIndex.objects.create(year=year, index=index)
        self._well()
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2024)[1], 0.40 * 1.1)
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2023)[1], 0.40)
        ExtractionWater.objects.update(costYear=2024)   # priced in 2024: 2024 is not inflated, 2023 is deflated
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2024)[1], 0.40)
        self.assertAlmostEqual(_water_inputs(self.city, [self.hood.pk], 2023)[1], 0.40 / 1.1)

    def test_no_wells_no_tariff(self):
        self.assertIsNone(_water_inputs(self.city, [self.hood.pk], 2025)[1])
