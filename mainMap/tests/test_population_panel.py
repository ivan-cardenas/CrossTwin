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

    def test_water_slider_sets_the_consumption_of_the_population_panels_water_cost(self):
        base = self._get().context['indicators']
        self.assertFalse(base['consumption_whatif'])
        # the water panel's consumption slider (a different panel, the same session)
        self.client.get('/watersupply/indicators/neighborhood/Panel Hood/2025/recalculate/', {'consumption': 100})
        ind = self._get().context['indicators']
        self.assertTrue(ind['consumption_whatif'])
        self.assertEqual(ind['consumption_L_d'], 100.0)
        self.assertAlmostEqual(ind['water_m3'], round(100 * 365 / 1000 * 2.2, 1))
        self.assertLess(ind['water_cost'], base['water_cost'])
        # an explicit parameter wins, and the stateless JSON endpoint ignores the session
        self.assertEqual(self._get(consumption=150).context['indicators']['consumption_L_d'], 150.0)
        with mock.patch('housing.calculations.households.income_histories', return_value=self.histories):
            data = self.client.get('/map/population/indicators/neighborhood/Panel Hood/2025/json/').json()
        self.assertEqual(data['indicators']['consumption_L_d'], 120.0)

    def _affordability(self, **kw):
        from housing.models import HousingAffordability
        defaults = dict(neighborhood=self.hood, year=2025, medianIncome=30000.0, medianRent=900.0,
                        medianMortgage=1300.0)
        defaults.update(kw)
        return HousingAffordability.objects.create(**defaults)

    def test_rent_and_mortgage_follow_the_year_with_the_cpi(self):
        from Energy.models import ConsumerPriceIndex

        for year, index in ((2024, 100.0), (2025, 110.0)):
            ConsumerPriceIndex.objects.create(year=year, index=index)
        aff = self._affordability(year=2024)
        ind = self._get(tenure='renter').context['indicators']   # the panel's year is 2025
        self.assertEqual(ind['housing_monthly'], round(aff.rentUsed * 1.1))
        self.assertEqual(self._get(tenure='owner').context['indicators']['housing_monthly'],
                         round(aff.mortgageUsed * 1.1))

    def test_rent_follows_the_rent_index_of_the_housing_app(self):
        aff = self._affordability(year=2024)
        rent_curve = {'observed': [(2024, 100.0), (2025, 105.0)], 'projected': []}
        with mock.patch('mainMap.views_population._housing_curves', return_value=(None, rent_curve)):
            ind = self._get(tenure='renter').context['indicators']
        self.assertEqual(ind['housing_monthly'], round(aff.rentUsed * 1.05))

    def test_mortgage_follows_the_house_price_index_of_the_housing_app(self):
        from Energy.models import ConsumerPriceIndex

        ConsumerPriceIndex.objects.create(year=2024, index=100.0)
        ConsumerPriceIndex.objects.create(year=2025, index=110.0)
        aff = self._affordability(year=2024)
        curve = {'observed': [(2024, 100.0), (2025, 120.0)], 'projected': [], 'base_year': 2019, 'growth_pct': None}
        with mock.patch('mainMap.views_population._housing_curves', return_value=(curve, None)):
            ind = self._get(tenure='owner').context['indicators']
            rent = self._get(tenure='renter').context['indicators']
        self.assertEqual(ind['housing_monthly'], round(aff.mortgageUsed * 1.2))   # the index, not the CPI
        self.assertEqual(rent['housing_monthly'], round(aff.rentUsed * 1.1))       # no rent curve: the CPI

    def test_a_household_pays_rent_or_mortgage_never_both(self):
        without = self._get().context['indicators']
        self.assertIsNone(without['housing_monthly'])
        aff = self._affordability()
        energy_water = without['expenses_total'] / 12
        for tenure, expected in (('renter', aff.rentUsed), ('owner', aff.mortgageUsed)):
            ind = self._get(tenure=tenure).context['indicators']
            self.assertEqual(ind['tenure'], tenure)
            self.assertEqual(ind['housing_monthly'], round(expected))
            self.assertEqual(ind['monthly_total'], round(energy_water + expected))
            keys = [b['key'] for b in ind['expense_bars']]
            own, other = ('rent', 'mortgage') if tenure == 'renter' else ('mortgage', 'rent')
            self.assertEqual(keys[0], own)
            self.assertNotIn(other, keys)
            self.assertAlmostEqual(sum(b['pct'] for b in ind['expense_bars']), 100.0, delta=0.3)
        renter, owner = (self._get(tenure=t).context['indicators'] for t in ('renter', 'owner'))
        self.assertGreater(owner['expense_quote_pct'], renter['expense_quote_pct'])   # the bigger payment

    def test_default_tenure_is_the_majority_one(self):
        self._affordability()
        from housing.models import HousingAffordability
        HousingAffordability.objects.update(rentalShareUsed=70.0)
        self.assertEqual(self._get().context['indicators']['tenure'], 'renter')
        HousingAffordability.objects.update(rentalShareUsed=20.0)
        ind = self._get().context['indicators']
        self.assertEqual(ind['tenure'], 'owner')
        self.assertEqual([o['key'] for o in ind['tenure_options'] if o['selected']], ['owner'])

    def test_tenure_choice_is_remembered_and_unavailable_tenure_falls_back(self):
        from housing.models import HousingAffordability
        self._affordability(medianMortgage=None)             # rent only
        self.assertEqual(self._get(tenure='owner').context['indicators']['tenure'], 'renter')
        HousingAffordability.objects.update(medianMortgage=1300.0)
        self.client.get('/map/population/indicators/neighborhood/Panel Hood/2025/recalculate/', {'tenure': 'owner'})
        self.assertEqual(self._get().context['indicators']['tenure'], 'owner')   # the session keeps it
        self.assertContains(self._get(), 'Owner household')
        self.assertContains(self._get(), 'pe-tenure-btn')

    def test_mortgage_slider_reprices_the_owner_payment(self):
        from housing.calculations import chain as housing_chain
        self._affordability(medianHousePrice=300000.0, mortgageRateUsed=4.0)
        stored = self._get(tenure='owner').context['indicators']
        self.assertFalse(stored['mortgage_rate_whatif'])
        # the housing panel's slider (another panel, the same session) sets the rate
        self.client.get('/housing/indicators/neighborhood/Panel Hood/2025/recalculate/', {'mortgage_rate': 7})
        ind = self._get(tenure='owner').context['indicators']
        payment = housing_chain.median_mortgage(300000.0, 7.0)
        self.assertTrue(ind['mortgage_rate_whatif'])
        self.assertEqual(ind['mortgage_rate_pct'], 7.0)
        self.assertEqual(ind['housing_monthly'], round(payment))
        self.assertEqual({b['key']: b['eur'] for b in ind['expense_bars']}['mortgage'], round(payment))
        self.assertContains(self._get(tenure='owner'), 'set in the housing panel')
        renter = self._get(tenure='renter').context['indicators']       # the slider does not touch the renter
        self.assertEqual(renter['housing_monthly'], round(self._rent()))

    def _rent(self):
        from housing.models import HousingAffordability
        return HousingAffordability.objects.get().rentUsed

    def test_quotes_use_the_income_of_the_tenure(self):
        from housing.models import TenureIncome
        self._affordability()
        # implied incomes (12 x net cost / woonquote): renters 18 000, owners 48 000, all 32 000
        TenureIncome.objects.create(city=self.city, year=2025, renterNetCost_EUR=600.0, renterWoonquote_pct=40.0,
                                    ownerNetCost_EUR=1000.0, ownerWoonquote_pct=25.0,
                                    allNetCost_EUR=800.0, allWoonquote_pct=30.0)
        renter, owner = (self._get(tenure=t).context['indicators'] for t in ('renter', 'owner'))
        self.assertTrue(renter['tenure_income_known'])
        self.assertLess(renter['tenure_income'], owner['tenure_income'])
        # the same standardised income, scaled by each tenure's factor (renters below, owners above the mean)
        base = self._get().context['indicators']['household_income']
        self.assertLess(renter['tenure_income'], base)
        self.assertGreater(owner['tenure_income'], base)
        self.assertContains(self._get(tenure='owner'), "owners' income")
