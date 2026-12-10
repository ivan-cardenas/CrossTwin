"""
Water and energy bills in the stored affordability burden.

DAG edges: Water_Tariff_Afford -> Income_Expenses, Energy_Cost -> Income_Expenses
"""
from unittest import mock

from django.test import SimpleTestCase, TestCase

from Energy.models import EnergyTariff
from housing import signals
from housing.calculations import chain, indicators
from housing.models import HousingAffordability
from watersupply.models import ConsumptionCapita
from watersupply.tests.factories import make_city, make_neighborhood

TARIFF = dict(gasTransport_EUR_yr=200, gasFixed_EUR_yr=100, gasVariable_EUR_m3=1.0, gasTax_EUR_m3=0.5,
              elecTransport_EUR_yr=300, elecFixed_EUR_yr=100, elecVariable_EUR_kWh=0.2, elecTax_EUR_kWh=0.1,
              taxReduction_EUR_yr=-500)


class UtilitiesEquationTest(SimpleTestCase):
    def test_utilities_are_added_to_both_tenures(self):
        self.assertEqual(chain.monthly_utilities(600, 1800), 200)
        self.assertEqual(chain.monthly_utilities(None, 1200), 100)
        self.assertIsNone(chain.monthly_utilities(None, None))
        result = chain.affordability_burdens(36_000, 700, None, 100, None, None, utilities=200)
        self.assertAlmostEqual(result["burden"], 0.30)
        self.assertIsNone(chain.affordability_burdens(36_000, None, None, 100, None, None, 200)["burden"])


class BurdenIncomeTest(SimpleTestCase):
    def test_only_an_imported_income_is_scaled(self):
        # couples without children: CBS factor 1.37
        income, scale = chain.burden_income(30_000, "CBS", 0, 2.0)
        self.assertAlmostEqual(scale, 1.37)
        self.assertAlmostEqual(income, 41_100)
        self.assertEqual(chain.burden_income(30_000, "", 0, 2.0), (30_000, None))
        self.assertEqual(chain.burden_income(30_000, "CBS", None, 2.0), (30_000, None))


class StoredUtilitiesTest(TestCase):
    def setUp(self):
        self.city = make_city()
        self.hood = make_neighborhood(self.city, avgHouseholdSize=2.0, gasUse_m3=1000, electricityUse_kWh=2000)
        self.record = HousingAffordability.objects.create(neighborhood=self.hood, year=2026, medianIncome=36_000.0,
                                                          medianRent=800.0)

    def _stored(self):
        self.record.refresh_from_db()
        return self.record

    def test_imported_income_is_scaled_in_the_stored_burden_and_the_slider(self):
        self.hood.onePersonHouseholds_pct = 0
        self.hood.save()
        record = self._stored()
        record.incomeSource = "CBS"
        record.save()
        self.assertAlmostEqual(record.equivalenceUsed, 1.37)
        self.assertAlmostEqual(record.housingCostBurden_pct, round(800 * 12 / (36_000 * 1.37) * 100, 2))
        moved = chain.what_if_affordability(indicators.what_if_records([record]), 4.0)
        self.assertAlmostEqual(moved["avg_burden_pct"], record.housingCostBurden_pct, places=1)

    def test_energy_tariff_reaches_the_burden(self):
        self.assertIsNone(self._stored().energyCostUsed_EUR_yr)
        tariff = EnergyTariff.objects.create(year=2026, **TARIFF)
        # gas 300 + 1000 x 1.5 = 1800; electricity 400 + 2000 x 0.3 - 500 = 500
        record = self._stored()
        self.assertEqual(record.energyCostUsed_EUR_yr, 2300)
        self.assertAlmostEqual(record.housingCostBurden_pct, round((800 * 12 + 2300) / 36_000 * 100, 2))
        tariff.gasVariable_EUR_m3 = 2.0
        tariff.save()
        self.assertEqual(self._stored().energyCostUsed_EUR_yr, 3300)

    def test_consumption_reaches_the_burden_and_the_slider_agrees(self):
        record = ConsumptionCapita.objects.create(city=self.city, year=2026, consumption_capita_L_d=100)
        # published Vitens 2026: 73 m3 x (1.34 + 0.477) + 56.68
        stored = self._stored()
        self.assertAlmostEqual(stored.waterCostUsed_EUR_yr, 189.32, places=2)
        self.assertIn("Vitens", stored.utilitySource)
        moved = chain.what_if_affordability(indicators.what_if_records([stored]), 4.0)
        self.assertAlmostEqual(moved["avg_burden_pct"], stored.housingCostBurden_pct, places=1)
        with mock.patch.object(signals, "_resave", wraps=signals._resave) as resave:
            record.save()                               # unchanged inputs: no refresh
            self.assertEqual(resave.call_count, 0)
            record.consumption_capita_L_d = 200
            record.save()
            self.assertEqual(resave.call_count, 1)

    def test_tariff_import_refreshes_each_neighborhood_once(self):
        with mock.patch.object(signals, "_resave", wraps=signals._resave) as resave:
            with signals.deferred_housing_refresh():
                for year in (2024, 2025, 2026):
                    EnergyTariff.objects.create(year=year, **TARIFF)
        self.assertEqual(resave.call_count, 1)
        self.assertEqual(self._stored().energyCostUsed_EUR_yr, 2300)
