"""
The inputs of the affordability stress that are derived, not typed: the income (CBS import), the house price (WOZ), the
mortgage payment (annuity at the DNB rate, the dashboard slider), the rent (median of the stored rentals, test_tenure.py)
and the rental share (mean of the other social profiles).

DAG edges: Property -> Mortgage, Central_Bank -> Mortgage, Mortgage -> Affordability_Stress, Social_Profile -> Affordability_Stress
"""
from unittest import mock

from django.test import SimpleTestCase, TestCase

from watersupply.tests.factories import make_city, make_neighborhood, make_polygon

from housing import signals, views
from housing.calculations import affordability, chain
from housing.calculations.indicators import calculate_affordability
from housing.models import HousingAffordability, MortgageRate, NeighborhoodSocialProfile, WOZValue
from importer import cbs_income

HEADLINE = chain.MORTGAGE_HEADLINE


def rate(year, pct, month=6):
    return MortgageRate.objects.create(year=year, month=month, ratePct=pct, **HEADLINE)


class MedianMortgageEquationTests(SimpleTestCase):
    def test_annuity_on_the_loan_to_value_of_the_price(self):
        # 300 000 EUR at 4 % over 30 years: the textbook payment of 1 432.25 EUR a month
        self.assertAlmostEqual(chain.median_mortgage(300_000, 4.0, 30, 1.0), 1432.25, places=2)
        self.assertAlmostEqual(chain.median_mortgage(300_000, 4.0, 30, 0.5), 716.12, places=2)

    def test_a_zero_rate_repays_linearly(self):
        self.assertAlmostEqual(chain.median_mortgage(360_000, 0.0, 30, 1.0), 1000.0)

    def test_without_a_price_or_a_rate_there_is_no_payment(self):
        self.assertIsNone(chain.median_mortgage(None, 4.0))
        self.assertIsNone(chain.median_mortgage(300_000, None))
        self.assertIsNone(chain.median_mortgage(0, 4.0))

    def test_the_rental_share_is_the_mean_of_the_others(self):
        self.assertAlmostEqual(chain.mean_rental_share([20.0, None, 40.0]), 30.0)
        self.assertIsNone(chain.mean_rental_share([None]))
        self.assertIsNone(chain.mean_rental_share([]))

    def test_the_burden_equation_is_the_stored_one(self):
        # blended: 25 % rental -> cost 0.25 x 1 000 + 0.75 x 2 000 = 1 750 -> 52.5 % of 40 000, high
        result = chain.affordability_burdens(40_000, 1000, 2000, 25.0, None, None)
        self.assertAlmostEqual(result["burden"], 0.525)
        self.assertEqual((result["level"], result["split"]), ("high", False))
        self.assertIsNone(chain.affordability_burdens(0, 1000, 2000, 25.0, None, None)["level"])

    def test_the_slider_recomputes_every_record_without_writing(self):
        records = [{"income": 40_000, "rent": None, "mortgage": None, "house_price": 300_000, "term": 30,
                    "share": 0.0, "ses": None, "factors": None, "level": "low"}]
        low = chain.what_if_affordability(records, 1.0)
        high = chain.what_if_affordability(records, 8.0)
        self.assertEqual((low["stress_distribution"], high["stress_distribution"]),
                         ({"low": 1, "moderate": 0, "high": 0}, {"low": 0, "moderate": 0, "high": 1}))
        self.assertLess(low["avg_mortgage"], high["avg_mortgage"])
        self.assertAlmostEqual(high["avg_mortgage"], chain.median_mortgage(300_000, 8.0))

    def test_a_record_without_a_price_keeps_its_stored_payment(self):
        records = [{"income": 40_000, "rent": None, "mortgage": 1500.0, "house_price": None, "term": 30,
                    "share": 0.0, "ses": None, "factors": None, "level": "low"}]
        self.assertEqual(chain.what_if_affordability(records, 9.0)["avg_mortgage"], 1500.0)


class DerivedInputsTests(TestCase):
    def setUp(self):
        self.hood = make_neighborhood()

    def _record(self, **kwargs):
        kwargs.setdefault("medianIncome", 40_000.0)
        return HousingAffordability.objects.create(neighborhood=self.hood, year=2024, **kwargs)

    def _woz(self, price=300_000.0, year=2024, hood=None):
        return WOZValue.objects.create(neighborhood=hood or self.hood, year=year, avgWOZ_EUR=price)

    def _profile(self, hood=None, **kwargs):
        return NeighborhoodSocialProfile.objects.create(neighborhood=hood or self.hood, geom=make_polygon(), **kwargs)

    def test_a_record_with_only_an_income_derives_price_mortgage_and_stress(self):
        self._woz()
        rate(2024, 4.0, 1), rate(2024, 4.0, 2)
        rec = self._record()
        self.assertEqual((rec.medianHousePrice, rec.housePriceSource), (300_000.0, f"{affordability.PRICE_FROM_WOZ} 2024"))
        self.assertAlmostEqual(rec.mortgageUsed, 1432.25, places=2)
        self.assertEqual(rec.mortgageRateUsed, 4.0)
        self.assertIn(chain.MORTGAGE_PAYMENT_METHOD, rec.mortgageSource)
        self.assertAlmostEqual(rec.housingCostBurden_pct, 12 * 1432.25 / 40_000 * 100, places=1)    # 43 %
        self.assertEqual(rec.affordabilityStressLevel, "high")
        self.assertIsNone(rec.medianMortgage)                       # the typed input is never overwritten
        self.assertAlmostEqual(rec.affordabilityIndex, 7.5)

    def test_a_typed_price_wins_over_the_woz_value(self):
        self._woz(250_000.0)
        rec = self._record(medianHousePrice=400_000.0)
        self.assertEqual((rec.medianHousePrice, rec.housePriceSource), (400_000.0, ""))

    def test_the_rate_is_that_of_the_year_else_the_latest_earlier_one(self):
        self._woz()
        rate(2022, 2.0)
        rec = self._record()
        self.assertEqual(rec.mortgageRateUsed, 2.0)
        self.assertIn("rate 2022", rec.mortgageSource)

    def test_without_a_rate_or_price_the_typed_mortgage_is_used(self):
        rec = self._record(medianMortgage=1200.0)
        self.assertEqual((rec.mortgageUsed, rec.mortgageSource), (1200.0, "stored median mortgage payment (input)"))
        self.assertIsNone(rec.mortgageRateUsed)

    def test_nothing_derivable_leaves_the_level_alone(self):
        rec = self._record(affordabilityStressLevel="moderate")
        self.assertIsNone(rec.mortgageUsed)
        self.assertEqual(rec.affordabilityStressLevel, "moderate")

    def test_the_rental_share_is_the_neighborhoods_own_else_the_mean_of_the_others(self):
        other_a, other_b = make_neighborhood(), make_neighborhood()
        self._profile(other_a, rentalHousing_pct=20.0)
        self._profile(other_b, rentalHousing_pct=40.0)
        rec = self._record(medianRent=1000.0, medianMortgage=2000.0)
        self.assertEqual((rec.rentalShareUsed, rec.rentalShareSource), (30.0, affordability.SHARE_FROM_OTHERS))
        self.assertAlmostEqual(rec.housingCostBurden_pct, 12 * (0.3 * 1000 + 0.7 * 2000) / 40_000 * 100)

        self._profile(rentalHousing_pct=50.0)           # its own profile replaces the fallback
        rec.refresh_from_db()
        self.assertEqual((rec.rentalShareUsed, rec.rentalShareSource), (50.0, affordability.SHARE_FROM_PROFILE))

    def test_no_profile_at_all_keeps_the_neutral_weight(self):
        rec = self._record(medianRent=1000.0, medianMortgage=2000.0)
        self.assertIsNone(rec.rentalShareUsed)
        self.assertAlmostEqual(rec.housingCostBurden_pct, 12 * 1500 / 40_000 * 100)

    def test_a_changed_profile_refreshes_the_records_that_use_the_mean(self):
        other = make_neighborhood()
        profile = self._profile(other, rentalHousing_pct=20.0)
        rec = self._record(medianRent=1000.0, medianMortgage=2000.0)
        self.assertEqual(rec.rentalShareUsed, 20.0)
        profile.rentalHousing_pct = 60.0
        profile.save()
        rec.refresh_from_db()
        self.assertEqual(rec.rentalShareUsed, 60.0)

    def test_a_new_mortgage_rate_or_woz_value_rederives_the_records(self):
        rec = self._record()
        self.assertIsNone(rec.mortgageUsed)
        self._woz()
        rec.refresh_from_db()
        self.assertEqual(rec.medianHousePrice, 300_000.0)
        rate(2024, 3.0)
        rec.refresh_from_db()
        self.assertAlmostEqual(rec.mortgageUsed, chain.median_mortgage(300_000.0, 3.0))
        rate(2024, 5.0, 7)                               # the year's mean is now 4 %
        rec.refresh_from_db()
        self.assertEqual(rec.mortgageRateUsed, 4.0)

    def test_only_the_headline_series_moves_the_mortgage(self):
        with mock.patch.object(signals, "refresh_mortgage_affordability") as refresh:
            MortgageRate.objects.create(year=2024, month=1, ratePct=3.0, instrument="Loans for house purchasing - Total",
                                        flowType="Outstanding amounts", maturity="Total", rateFixation="Total")
            refresh.assert_not_called()
            rate(2024, 3.0)
            refresh.assert_called_once_with(2024)

    def test_raw_saves_do_not_cascade(self):
        with mock.patch.object(signals, "refresh_mortgage_affordability") as refresh:
            signals.mortgage_rate_changed(MortgageRate, mock.Mock(**HEADLINE, year=2024), raw=True)
        refresh.assert_not_called()

    def test_the_dnb_import_refreshes_the_records(self):
        from importer import dnb_mortgage

        self._woz()
        rec = self._record()
        dnb_mortgage.load_rows([{"year": 2024, "month": 1, **{"instrument": HEADLINE["instrument"], "flowType": HEADLINE["flowType"],
                                                               "maturity": "Total", "rateFixation": "Total"}, "ratePct": 3.5}])
        rec.refresh_from_db()
        self.assertEqual(rec.mortgageRateUsed, 3.5)


class RateSliderTests(TestCase):
    """The dashboard's mortgage-rate slider recomputes the stress without writing; its default equals the stored levels."""

    def setUp(self):
        self.city = make_city(cityName="Testville")
        self.hood = make_neighborhood(city=self.city)
        WOZValue.objects.create(neighborhood=self.hood, year=2024, avgWOZ_EUR=300_000.0)
        rate(2024, 2.0)
        self.rec = HousingAffordability.objects.create(neighborhood=self.hood, year=2024, medianIncome=40_000.0)

    def _indicators(self, **overrides):
        return views._build_indicators(views._get_adminUnit_data("city", "Testville", 2024), **overrides)

    def test_the_default_rate_is_the_stored_record(self):
        out = self._indicators()
        stored = calculate_affordability(self.city, 2024)
        self.assertFalse(out["mortgage_rate_whatif"])
        self.assertEqual(out["avg_monthly_payment"], self.rec.mortgageUsed)
        self.assertEqual(out["cost_burden_pct"], round(self.rec.housingCostBurden_pct, 1))
        self.assertEqual((out["stress_low"], out["stress_moderate"], out["stress_high"]),
                         tuple(stored["stress_distribution"][k] for k in ("low", "moderate", "high")))

    def test_the_slider_recomputes_payment_burden_and_level_and_writes_nothing(self):
        before = self._indicators()
        moved = self._indicators(mortgage_rate_override=8.0)
        self.assertTrue(moved["mortgage_rate_whatif"])
        self.assertAlmostEqual(moved["avg_monthly_payment"], chain.median_mortgage(300_000.0, 8.0))
        self.assertGreater(moved["cost_burden_pct"], before["cost_burden_pct"])
        # 300 000 EUR at 2 % is 33 % of 40 000 EUR (moderate); at 8 % it is 53 % (high)
        self.assertEqual((before["stress_moderate"], moved["stress_high"]), (1, 1))
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.mortgageRateUsed, 2.0)
        self.assertEqual(self.rec.affordabilityStressLevel, "moderate")


class IncomeImportTests(TestCase):
    ROWS = [{"WijkenEnBuurten": "BU01530101", "GemGestandaardiseerdInkomen_83": 31.4, "low": 52.0, "high": 8.0},
            {"WijkenEnBuurten": "BU01530102", "GemGestandaardiseerdInkomen_83": None},    # withheld by CBS
            {"WijkenEnBuurten": "BU01539999", "GemGestandaardiseerdInkomen_83": 29.0},    # not stored
            {"WijkenEnBuurten": "GM0153", "GemGestandaardiseerdInkomen_83": 27.0}]
    DATASET = {"table_id": "85984NED", "params": {"year": 2024, "income_key": "GemGestandaardiseerdInkomen_83",
                                                  "low_key": "low", "high_key": "high"}}

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        make_neighborhood(id="BU01530102", city=self.city, geom=make_polygon(258000.0, 470000.0, 1000))

    def _fetch(self):
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json = mock.Mock(return_value={"value": self.ROWS})
        with mock.patch("importer.cbs_income.requests.get", return_value=response):
            return cbs_income.fetch(self.DATASET)

    def test_parse_keeps_buurt_codes_with_a_value_in_euro(self):
        self.assertEqual(cbs_income.parse_rows(self.ROWS, "GemGestandaardiseerdInkomen_83", "low", "high"),
                         {"BU01530101": (31_400.0, 52.0, 8.0), "BU01539999": (29_000.0, None, None)})

    def test_the_import_creates_one_record_per_stored_neighborhood_with_a_value(self):
        WOZValue.objects.create(neighborhood=self.hood, year=2024, avgWOZ_EUR=300_000.0)
        rate(2024, 4.0)
        result = self._fetch()
        self.assertEqual((result.status, result.records_created, result.records_updated), ("success", 1, 0))
        rec = HousingAffordability.objects.get()
        self.assertEqual((rec.neighborhood_id, rec.year, rec.medianIncome), ("BU01530101", 2024, 31_400.0))
        self.assertEqual((rec.lowIncomeShare_pct, rec.highIncomeShare_pct), (52.0, 8.0))
        self.assertIn("85984NED", rec.incomeSource)
        self.assertIn("not a median", rec.incomeSource)
        self.assertIsNotNone(rec.mortgageUsed)
        self.assertIn(rec.affordabilityStressLevel, {"low", "moderate", "high"})
        self.assertIn("1 stored neighborhood(s) without a CBS value", result.message)

    def test_a_second_import_updates_instead_of_duplicating(self):
        self._fetch()
        result = self._fetch()
        self.assertEqual((result.records_created, result.records_updated, HousingAffordability.objects.count()), (0, 1, 1))

    def test_the_catalog_names_the_table_and_column_of_every_year(self):
        from importer.external_catalog import CATALOG_BY_KEY

        entry = CATALOG_BY_KEY["CBS_Income_2024"]
        self.assertEqual((entry["format"], entry["table_id"], entry["params"]["income_key"]),
                         ("odata_buurt_income", "85984NED", "GemGestandaardiseerdInkomen_83"))
        self.assertEqual(len([k for k in CATALOG_BY_KEY if k.startswith("CBS_Income_20")]), 6)
        self.assertEqual(CATALOG_BY_KEY["CBS_Income_Classes"]["format"], "odata_income_classes")


class IncomeClassImportTests(TestCase):
    def test_the_deciles_of_every_year_are_stored_and_a_rerun_updates(self):
        from housing.models import IncomeClassMean
        from importer import cbs_income_classes

        rows = [{"KenmerkenVanHuishoudens": str(1020870 + 10 * i), "Perioden": "2024JJ00", "GemiddeldGestandaardiseerdInkomen_3": 10.0 + i}
                for i in range(10)]
        rows += [{"KenmerkenVanHuishoudens": "1050010", "Perioden": "2024JJ00", "GemiddeldGestandaardiseerdInkomen_3": 41.9},   # not a decile
                 {"KenmerkenVanHuishoudens": "1020870", "Perioden": "2024MM01", "GemiddeldGestandaardiseerdInkomen_3": 1.0}]  # not annual

        def run():
            response = mock.Mock()
            response.raise_for_status = mock.Mock()
            response.json = mock.Mock(return_value={"value": rows})
            with mock.patch("importer.cbs_income_classes.requests.get", return_value=response):
                return cbs_income_classes.fetch({})

        result = run()
        self.assertEqual((result.status, result.records_created), ("success", 10))
        means, year = IncomeClassMean.latest_means()
        self.assertEqual((year, means[1], means[10]), (2024, 10_000.0, 19_000.0))
        rows[0]["GemiddeldGestandaardiseerdInkomen_3"] = 11.0
        again = run()
        self.assertEqual((again.records_created, again.records_updated, IncomeClassMean.objects.count()), (0, 1, 10))
        self.assertEqual(IncomeClassMean.latest_means()[0][1], 11_000.0)

    def test_decile_codes(self):
        from importer import cbs_income_classes

        self.assertEqual([cbs_income_classes.decile_of(c) for c in (1020870, "1020960", 1020875, "A025340", 1050010)],
                         [1, 10, None, None, None])
