from unittest import mock

from django.test import SimpleTestCase, TestCase

from Energy.models import EnergyTariff
from Energy.tests.test_energy_cost import TARIFF_2025
from mainMap.charts import build_income_chart
from watersupply.tests.factories import (
    make_city, make_consumption_capita, make_district, make_metered_residential, make_neighborhood, make_users_location,
)

HISTORIES = {}   # filled per test: {neighborhood id: (observed, trend)}


class IncomeChartTests(SimpleTestCase):
    def test_observed_solid_projected_dashed_and_marker(self):
        points = [{'year': 2020, 'income': 30000, 'projected': False},
                  {'year': 2021, 'income': 31000, 'projected': False},
                  {'year': 2022, 'income': 31620, 'projected': True}]
        chart = build_income_chart(points, 2022)
        self.assertTrue(chart['observed_path'].startswith('M'))
        self.assertTrue(chart['has_projection'])
        self.assertEqual(chart['marker']['year'], 2022)
        self.assertEqual(chart['last_observed_year'], 2021)

    def test_needs_two_points(self):
        self.assertIsNone(build_income_chart([{'year': 2020, 'income': 1, 'projected': False}]))


class PopulationPanelTests(TestCase):
    def setUp(self):
        self.city = make_city(cityName="Panel City")
        district = make_district(city=self.city)
        self.hood = make_neighborhood(
            district=district, neighborhoodName="Panel Hood", currentPopulation=2000, households=1000,
            onePersonHouseholds_pct=40, avgHouseholdSize=2.2, age0_15_pct=15, age15_25_pct=10, age25_45_pct=30,
            age45_65_pct=25, age65plus_pct=20, gasUse_m3=1000, electricityUse_kWh=2500, gasFreeDwellings_pct=0,
            socialAssistance=40, aowRecipients=400, energyDataSource="CBS Wijken en Buurten 2024 (PDOK)")
        EnergyTariff.objects.create(**{k: v for k, v in TARIFF_2025.items()})
        make_consumption_capita(city=self.city, year=2024, consumption_capita_L_d=120.0)
        make_metered_residential(user_location=make_users_location(neighborhood=self.hood),
                                 userTariff_EUR_m3=1.10, functional_meters=10).save()
        self.histories = {self.hood.pk: ({2023: 30000.0}, {'last_year': 2023, 'last_income': 30000.0, 'growth_pct': 0.0})}

    def _get(self, **params):
        with mock.patch('housing.calculations.households.income_histories', return_value=self.histories):
            return self.client.get('/map/population/indicators/neighborhood/Panel Hood/2025/', params,
                                   HTTP_HX_REQUEST='true')

    def test_panel_renders_income_expenses_and_profile(self):
        response = self._get()
        self.assertEqual(response.status_code, 200)
        ind = response.context['indicators']
        equivalence = 0.4 + 0.6 * 1.67
        self.assertEqual(ind['household_income'], round(30000 * equivalence))
        self.assertEqual(ind['energy']['total'], round(2298.51))
        self.assertAlmostEqual(ind['water_m3'], round(120 * 365 / 1000 * 2.2, 1))
        self.assertEqual(ind['water_cost'], round(120 * 365 / 1000 * 2.2 * 1.10))
        self.assertAlmostEqual(ind['energy_quote_pct'], round(100 * 2298.51 / (30000 * equivalence), 1))
        self.assertAlmostEqual(ind['profile']['social_assistance_per_1000'], 20.0)
        self.assertContains(response, 'Household Income')
        self.assertContains(response, 'Energy and Water Costs')

    def test_energy_price_what_if_writes_nothing_and_raises_cost(self):
        base = self._get().context['indicators']['energy']['total']
        with mock.patch('housing.calculations.households.income_histories', return_value=self.histories):
            response = self.client.get('/map/population/indicators/neighborhood/Panel Hood/2025/recalculate/',
                                       {'energy_price_pct': 50})
        self.assertGreater(response.context['indicators']['energy']['total'], base)
        self.assertEqual(EnergyTariff.objects.get().gasVariable_EUR_m3, TARIFF_2025['gasVariable_EUR_m3'])

    def test_unknown_unit(self):
        response = self.client.get('/map/population/indicators/neighborhood/Nowhere/2025/json/')
        self.assertEqual(response.status_code, 404)
