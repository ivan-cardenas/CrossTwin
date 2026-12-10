"""
DAG edge Water_Tariff_Afford -> CollectionRatio: the households that cannot afford the tariff are not collected,
so the revenue falls against the OPEX.
"""
from unittest import mock

from django.test import SimpleTestCase, TestCase

from housing.calculations import chain as housing_chain
from housing.models import HousingAffordability
from watersupply.calculations import chain
from watersupply.calculations.indicators import calculate_collection_ratio, calculate_opex_recovery
from watersupply.models import MeteredResidential

from .factories import (make_city, make_consumption_capita, make_metered_residential, make_neighborhood,
                        make_users_location)


class AffordabilityEquationTests(SimpleTestCase):
    def test_pinned_values(self):
        self.assertEqual(chain.water_burden_pct(30.0, 1000.0), 3.0)
        self.assertEqual(chain.affordable_share(6.0, 3.0), 0.5)     # twice the threshold: half is payable
        self.assertEqual(chain.affordable_share(2.0, 3.0), 1.0)     # within the threshold: all
        self.assertEqual(chain.effective_collection_ratio(350, 400, 0.5), 350 / 400 * 0.5)

    def test_missing_inputs_keep_the_stored_value(self):
        self.assertIsNone(chain.water_burden_pct(None, 1000.0))
        self.assertIsNone(chain.water_burden_pct(30.0, 0))
        self.assertIsNone(chain.affordable_share(None, 3.0))
        self.assertEqual(chain.effective_collection_ratio(350, 400, None), 350 / 400)
        self.assertEqual(chain.effective_collection_ratio(0, 0, 0.5), 0.0)


class CollectionAffordabilityTests(TestCase):
    """The burden is the Population panel's water quote: household bill / (standardised income x equivalence)."""

    def setUp(self):
        self.city = make_city()
        self.hood = make_neighborhood(city=self.city)
        type(self.hood).objects.filter(pk=self.hood.pk).update(avgHouseholdSize=2.0, onePersonHouseholds_pct=30.0)
        self.users = make_users_location(neighborhood=self.hood, populationServed=1200)
        make_consumption_capita(city=self.city, consumption_capita_L_d=120.0, year=2024)
        self.bill = 120.0 * 365 / 1000 * 2.0 * 0.50          # 43.8 EUR/yr for 2 persons
        self.equivalence = housing_chain.mean_equivalence_scale(30.0, 2.0)

    def _income(self, standardised, year=2023):
        HousingAffordability.objects.create(neighborhood=self.hood, year=year, medianIncome=standardised,
                                            incomeSource="CBS test")

    def _meter(self, **kw):
        mr = make_metered_residential(user_location=self.users, installed_meters=400, collected_meters=400,
                                      userTariff_EUR_m3=0.50, userAffordability_PCT=3.0, **kw)
        mr.save()
        return mr

    def test_unaffordable_tariff_lowers_the_recovery(self):
        self._income(700.0)
        mr = self._meter()
        burden = 100.0 * self.bill / (700.0 * self.equivalence)
        self.assertGreater(burden, 3.0)
        self.assertAlmostEqual(mr.affordability_burden_PCT, burden)
        self.assertAlmostEqual(mr.affordable_share, 3.0 / burden)
        full = 120.0 / 1000 * 365 * 1200 * 0.50
        self.assertAlmostEqual(mr.Recovery_EUR, full * 3.0 / burden, places=2)

    def test_affordable_tariff_collects_everything(self):
        self._income(40_000.0)
        mr = self._meter()
        self.assertEqual(mr.affordable_share, 1.0)
        self.assertAlmostEqual(mr.Recovery_EUR, 120.0 / 1000 * 365 * 1200 * 0.50, places=2)

    def test_without_income_the_stored_ratio_stays(self):
        mr = self._meter()
        self.assertIsNone(mr.affordable_share)
        self.assertAlmostEqual(mr.Recovery_EUR, 120.0 / 1000 * 365 * 1200 * 0.50, places=2)

    def test_dashboard_matches_the_stored_ratio(self):
        self._income(700.0)
        mr = self._meter()
        expected = round(chain.effective_collection_ratio(mr.collected_meters, mr.installed_meters,
                                                          mr.affordable_share) * 100, 1)
        self.assertEqual(calculate_collection_ratio(self.city.province), expected)
        self.assertLess(expected, 100.0)
        self.assertEqual(MeteredResidential.objects.get(pk=mr.pk).affordable_share, mr.affordable_share)

    def test_collection_follows_the_income_and_the_price_of_the_year(self):
        self._income(700.0, year=2023)
        self._income(1400.0, year=2030)
        self._meter()
        province = self.city.province
        cpi = {2023: 100.0, 2030: 100.0}      # flat prices: only the income moves
        with mock.patch('watersupply.calculations.collection.cpi_by_year', return_value=cpi):
            at_2023 = calculate_collection_ratio(province, 2023)
            at_2030 = calculate_collection_ratio(province, 2030)
        self.assertLess(at_2023, at_2030)             # twice the income: a lighter burden, more collected
        cpi = {2023: 100.0, 2030: 200.0}      # the tariff doubles with the income: back to the 2023 burden
        with mock.patch('watersupply.calculations.collection.cpi_by_year', return_value=cpi):
            self.assertAlmostEqual(calculate_collection_ratio(province, 2030), at_2023, places=1)

    def test_revenue_follows_the_year_and_matches_the_stored_one(self):
        self._income(700.0, year=2023)
        self._income(1400.0, year=2030)
        mr = self._meter()
        province = self.city.province
        flat = {2023: 100.0, 2030: 100.0}
        with mock.patch('watersupply.calculations.collection.cpi_by_year', return_value=flat):
            at_2023 = calculate_opex_recovery(2023, province)['revenue_EUR']
        self.assertAlmostEqual(at_2023, mr.Recovery_EUR, places=1)          # the stored value is the tariff year's
        doubled = {2023: 100.0, 2030: 200.0}
        with mock.patch('watersupply.calculations.collection.cpi_by_year', return_value=doubled):
            at_2030 = calculate_opex_recovery(2030, province)['revenue_EUR']
        # tariff x2 and income x2: the same burden and collection, so the revenue doubles
        self.assertAlmostEqual(at_2030, 2 * at_2023, places=1)
        with mock.patch('watersupply.calculations.collection.cpi_by_year', return_value=flat):
            self.assertGreater(calculate_opex_recovery(2030, province)['revenue_EUR'], at_2023)  # richer: pays more
