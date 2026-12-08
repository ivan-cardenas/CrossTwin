"""
Affordability stress per household: the seeded household draw, the income trend of the CBS history, the equivalence
scale and the stress of each dwelling's household (housing/calculations/chain.py, households.py).

DAG edges: Household_Size -> Property, Income_Expenses -> Affordability_Stress, Mortgage -> Affordability_Stress,
Social_Profile -> Affordability_Stress (per household)
"""
import math
from collections import Counter

from django.contrib.gis.geos import Point
from django.test import SimpleTestCase, TestCase, tag

from builtup.models import Building, Property
from watersupply.tests.factories import make_city, make_neighborhood, make_polygon

from housing import views
from housing.calculations import chain, households
from housing.models import Household, HouseholdSize, HousingAffordability, MortgageRate, Rentals, WOZValue

DWELLING = ["Residential function"]
SRID = 28992


class HouseholdEquationTests(SimpleTestCase):
    def test_equivalence_scale_is_the_cbs_table_and_its_formula(self):
        self.assertEqual(chain.equivalence_scale(1, 0), 1.0)
        self.assertEqual(chain.equivalence_scale(2, 0), 1.37)             # CBS: a couple without children
        self.assertEqual(chain.equivalence_scale(1, 2), 1.51)             # CBS: a single parent with two children
        self.assertEqual(chain.equivalence_scale(2, 2), 1.88)
        self.assertAlmostEqual(chain.equivalence_scale(5, 0), math.sqrt(5))             # outside the table: sqrt(Pv + 0.8 Pk)
        self.assertAlmostEqual(chain.equivalence_scale(2, 6), math.sqrt(2 + 0.8 * 6))

    def test_the_formula_reproduces_the_table_cells_that_cbs_derived_from_it(self):
        for (adults, children), factor in chain.CBS_EQUIVALENCE.items():
            if adults >= 3:
                self.assertAlmostEqual(math.sqrt(adults + 0.8 * children), factor, places=2)

    def test_class_means_shares_and_factors_keep_the_neighborhood_mean(self):
        deciles = dict(zip(range(1, 11), [12.5, 21.8, 26.3, 30.2, 34.4, 38.6, 43.1, 48.5, 56.2, 107.1]))
        means = chain.class_means(deciles)
        self.assertAlmostEqual(means["low"], (12.5 + 21.8 + 26.3 + 30.2) / 4)
        self.assertAlmostEqual(means["high"], (56.2 + 107.1) / 2)
        self.assertIsNone(chain.class_means({1: 1.0}))
        shares = chain.class_shares(60.0, 5.0)                              # a poor neighborhood
        for name, share in {"low": 0.6, "middle": 0.35, "high": 0.05}.items():
            self.assertAlmostEqual(shares[name], share)
        self.assertAlmostEqual(sum(chain.class_shares(80.0, 40.0).values()), 1.0)          # impossible shares are scaled
        self.assertIsNone(chain.class_shares(None, 5.0))
        factors = chain.class_factors(shares, means)
        self.assertAlmostEqual(sum(shares[c] * factors[c] for c in shares), 1.0)            # the mean is unchanged
        self.assertLess(factors["low"], factors["middle"])
        self.assertLess(factors["middle"], factors["high"])
        self.assertIsNone(chain.class_factors(None, means))

    def test_the_class_draw_is_seeded_and_hits_the_shares(self):
        shares = chain.class_shares(40.0, 20.0)
        drawn = chain.draw_income_classes(list(range(1, 101)), shares, 1, "BU1")
        self.assertEqual(drawn, chain.draw_income_classes(list(range(1, 101)), shares, 1, "BU1"))
        self.assertEqual(Counter(drawn.values()), {"low": 40, "middle": 40, "high": 20})
        self.assertEqual(chain.draw_income_classes([1, 2], None, 1, "x"), {})

    def test_the_draw_is_seeded_and_hits_the_one_person_share(self):
        pks = list(range(1, 201))
        drawn = chain.draw_households(pks, 40.0, 3.0, seed=1, key="BU1")
        self.assertEqual(drawn, chain.draw_households(pks, 40.0, 3.0, seed=1, key="BU1"))
        self.assertNotEqual(drawn, chain.draw_households(pks, 40.0, 3.0, seed=2, key="BU1"))
        counts = Counter(adults for adults, _ in drawn.values())
        self.assertEqual(counts[1], 80)                                    # 40 % of 200
        self.assertTrue(all(a == 2 for a, _ in drawn.values() if a != 1))  # the others are couples

    def test_children_follow_the_multi_person_size(self):
        drawn = chain.draw_households(list(range(1, 1001)), 0.0, 3.4, seed=1, key="x")
        mean_size = sum(a + c for a, c in drawn.values()) / len(drawn)
        self.assertAlmostEqual(mean_size, 3.4, delta=0.1)
        self.assertEqual({c for _, c in drawn.values()}, {1, 2})           # floor and ceil of 1.4 children
        self.assertEqual({c for _, c in chain.draw_households([1, 2, 3], 0.0, None, 1, "x").values()}, {0})

    def test_no_share_no_household(self):
        self.assertIsNone(chain.draw_households([1, 2], None, 3.0, 1, "x"))


class IncomeTrendTests(SimpleTestCase):
    GROWING = [(2019, 30_000.0), (2020, 31_500.0), (2021, 33_075.0), (2022, 34_729.0), (2023, 36_465.0), (2024, 38_289.0)]  # +5 %

    def test_the_log_linear_trend_recovers_a_constant_growth(self):
        growth, r2, n = chain.income_growth(self.GROWING)
        self.assertAlmostEqual(growth, 5.0, places=1)
        self.assertAlmostEqual(r2, 1.0, places=3)
        self.assertEqual(n, 6)

    def test_too_few_years_hold_the_last_income(self):
        trend = chain.income_trend([(2023, 30_000.0), (2024, 31_000.0)])
        self.assertEqual((trend["growth_pct"], trend["last_income"]), (0.0, 31_000.0))
        self.assertIsNone(chain.income_trend([]))

    def test_the_own_trend_is_shrunk_toward_the_municipality_and_clamped(self):
        own = chain.income_trend(self.GROWING)
        self.assertAlmostEqual(own["growth_pct"], 5.0, places=1)                              # inside the clamp
        shrunk = chain.income_trend(self.GROWING, prior_growth_pct=1.0)
        weight = 6 / (6 + chain.INCOME_SHRINK_YEARS)
        self.assertAlmostEqual(shrunk["growth_pct"], weight * 5.0 + (1 - weight) * 1.0, places=1)
        wild = chain.income_trend([(y, v * 2 ** (y - 2019)) for y, v in self.GROWING])
        self.assertEqual(wild["growth_pct"], chain.INCOME_GROWTH_MAX)                          # 100 % clamped

    def test_observed_years_are_exact_and_later_years_follow_the_trend(self):
        observed = dict(self.GROWING)
        trend = chain.income_trend(self.GROWING)
        self.assertEqual(chain.income_at(observed, trend, 2021), (33_075.0, False))
        value, projected = chain.income_at(observed, trend, 2030)
        self.assertTrue(projected)
        self.assertAlmostEqual(value, 38_289.0 * (1 + trend["growth_pct"] / 100) ** 6)
        self.assertEqual(chain.income_at(observed, trend, 2015), (30_000.0, False))      # before the history: the earliest
        self.assertEqual(chain.income_at({}, None, 2030), (None, False))


class HouseholdStressEquationTests(SimpleTestCase):
    def test_two_incomes_carry_the_same_cost_lighter(self):
        # 1 000 EUR/month on a standardised 30 000 EUR: alone 40 % (high), as a couple 12 000 / (1.37 x 30 000) = 29.2 % (low)
        alone = chain.household_stress(1, 0, 30_000, 1000, None)
        couple = chain.household_stress(2, 0, 30_000, 1000, None)
        self.assertAlmostEqual(alone[0], 0.40)
        self.assertEqual((alone[1], couple[1]), ("high", "low"))
        self.assertAlmostEqual(couple[0], 12 * 1000 / (30_000 * 1.37))

    def test_children_lower_the_standardised_income_share(self):
        self.assertEqual(chain.household_stress(2, 2, 30_000, 1000, None)[0], 12 * 1000 / (30_000 * 1.88))

    def test_a_poorer_class_of_the_same_neighborhood_is_more_stressed(self):
        # the same couple, the same 800 EUR rent, the same neighborhood mean: only the income class differs
        low = chain.household_stress(2, 0, 30_000, 800, None, class_factor=0.5)
        high = chain.household_stress(2, 0, 30_000, 800, None, class_factor=2.0)
        self.assertEqual((low[1], high[1]), ("high", "low"))
        self.assertAlmostEqual(low[0], 12 * 800 / (30_000 * 0.5 * 1.37))

    def test_missing_income_or_cost_gives_no_level(self):
        self.assertEqual(chain.household_stress(1, 0, None, 1000, None), (None, None))
        self.assertEqual(chain.household_stress(1, 0, 30_000, None, None), (None, None))

    def test_the_ses_and_tenure_factor_apply(self):
        plain = chain.household_stress(1, 0, 30_000, 700, None)[0]                  # 28 %
        self.assertEqual(chain.household_stress(1, 0, 30_000, 700, -2.0)[1], "moderate")    # 28 % x 1.2
        self.assertEqual(plain and chain.household_stress(1, 0, 30_000, 700, None)[1], "low")
        self.assertAlmostEqual(chain.household_stress(1, 0, 30_000, 700, None, tenure_factor=0.5)[0], plain * 2)

    def _area(self, **kwargs):
        observed = {2024: 30_000.0}
        return {"observed": observed, "trend": chain.income_trend(list(observed.items())), "ses": None,
                "renter_factor": None, "owner_factor": None, **kwargs}

    def test_distribution_by_earners_and_skipped(self):
        homes = [{"area": "a", "adults": 1, "children": 0, "rented": True, "rent": 1000.0, "price": None},
                 {"area": "a", "adults": 2, "children": 0, "rented": True, "rent": 1000.0, "price": None},
                 {"area": "a", "adults": 2, "children": 0, "rented": False, "rent": None, "price": None},   # no price: skipped
                 {"area": "zz", "adults": 1, "children": 0, "rented": True, "rent": 500.0, "price": None}]   # no income: skipped
        out = chain.household_distribution(homes, {"a": self._area()}, 2024, 4.0)
        self.assertEqual((out["households"], out["skipped"]), (2, 2))
        self.assertEqual(out["earners"][1], {"low": 0, "moderate": 0, "high": 1})
        self.assertEqual(out["earners"][2], {"low": 1, "moderate": 0, "high": 0})
        self.assertFalse(out["projected"])

    def test_owners_follow_the_rate_and_the_price_index_and_rents_the_rent_index(self):
        owner = [{"area": "a", "adults": 2, "children": 0, "rented": False, "rent": None, "price": 300_000.0}]
        cheap = chain.household_distribution(owner, {"a": self._area()}, 2024, 1.0)
        dear = chain.household_distribution(owner, {"a": self._area()}, 2024, 8.0)
        self.assertEqual((cheap["levels"]["low"], dear["levels"]["high"]), (1, 1))
        self.assertAlmostEqual(dear["mean_burden_pct"], round(100 * 12 * chain.median_mortgage(300_000, 8.0) / (30_000 * 1.37), 1))
        rented = [{"area": "a", "adults": 1, "children": 0, "rented": True, "rent": 700.0, "price": None}]
        self.assertEqual(chain.household_distribution(rented, {"a": self._area()}, 2024, 4.0)["levels"]["low"], 1)
        self.assertEqual(chain.household_distribution(rented, {"a": self._area()}, 2024, 4.0, rent_factor=1.5)["levels"]["high"], 1)

    def test_the_distribution_is_split_by_income_class(self):
        homes = [{"area": "a", "adults": 2, "children": 0, "income_class": c, "rented": True, "rent": 800.0, "price": None}
                 for c in ("low", "middle", "high")]
        area = self._area(class_factors={"low": 0.5, "middle": 1.0, "high": 2.0})
        out = chain.household_distribution(homes, {"a": area}, 2024, 4.0)
        self.assertEqual((out["classes"]["low"]["high"], out["classes"]["middle"]["low"], out["classes"]["high"]["low"]), (1, 1, 1))
        # without class factors every household has the neighborhood mean
        plain = chain.household_distribution(homes, {"a": self._area()}, 2024, 4.0)
        self.assertEqual(plain["levels"], {"low": 3, "moderate": 0, "high": 0})

    def test_price_to_income_is_the_ratio_of_the_medians(self):
        self.assertEqual(chain.price_to_income([200_000, 300_000, 400_000], [30_000, 50_000]), 300_000 / 40_000)
        self.assertIsNone(chain.price_to_income([], [30_000]))
        self.assertIsNone(chain.price_to_income([300_000], [None]))

    def test_price_to_income_takes_the_demographia_category(self):
        # Demographia 2025: 3.0 & under, 3.1-4.0, 4.1-5.0, 5.1-8.9, 9.0 & over, on the ratio rounded to one decimal
        self.assertEqual([chain.pti_band(r)["key"] for r in (3.0, 3.04, 3.1, 4.0, 5.0, 5.1, 8.9, 8.96, 9.0, 14.0)],
                         ["affordable", "affordable", "moderate", "moderate", "serious", "severe", "severe",
                          "impossible", "impossible", "impossible"])
        self.assertEqual(chain.pti_band(9.0)["status"], "critical")
        self.assertIsNone(chain.pti_band(None))

    def test_the_ruler_fills_one_cell_per_year_of_income(self):
        cells = views._pti_ruler(5.5)
        self.assertEqual(len(cells), chain.PTI_SCALE_YEARS)
        self.assertEqual([c["fill"] for c in cells[:7]], [100, 100, 100, 100, 100, 50, 0])
        self.assertEqual([c["status"] for c in cells[2:7]], ["ok", "warn", "warn", "bad", "bad"])

    def test_the_ruler_bands_move_with_the_cost_factor(self):
        # with a cost factor of 2 the price boundaries 3 / 5 / 8.9 fall at 6 / 10 / 17.8 years of income
        cells = views._pti_ruler(20.0, 2.0)
        self.assertEqual([c["status"] for c in cells[4:12]], ["ok", "ok", "warn", "warn", "warn", "warn", "bad", "bad"])
        self.assertEqual([c["status"] for c in cells[16:19]], ["bad", "critical", "critical"])
        self.assertEqual(views._pti_marks(2.0), [0, 6.0, 10.0, 17.8, chain.PTI_SCALE_YEARS])

    def test_the_purchase_cost_factor_adds_every_annuity_payment(self):
        # 12 x 30 annuity payments at 4 % on 1 EUR: 360 x 0.004774 = 1.7187; no interest repays the price alone
        self.assertAlmostEqual(chain.purchase_cost_factor(4.0), 1.71870, places=4)
        self.assertEqual(chain.purchase_cost_factor(0.0), 1.0)
        # a 10 % down payment: 0.1 + 0.9 x 1.7187
        self.assertAlmostEqual(chain.purchase_cost_factor(4.0, ltv=0.9), 0.1 + 0.9 * 1.718695, places=5)
        self.assertIsNone(chain.purchase_cost_factor(None))

    def test_the_market_rent_of_the_year_is_rent_per_sqm_times_the_typical_dwelling(self):
        # medians 60, 80 and 100 m2: typical dwelling 80 m2; 25 EUR/m2 -> 2 000 EUR a month
        self.assertEqual(chain.typical_dwelling_area([60.0, 80.0, 100.0, None]), 80.0)
        self.assertEqual(chain.unit_market_rent(25.0, [60.0, 80.0, 100.0]), 2_000.0)
        self.assertIsNone(chain.unit_market_rent(None, [80.0]))
        self.assertIsNone(chain.unit_market_rent(25.0, []))

    def test_cost_to_income_is_the_price_multiple_plus_interest(self):
        self.assertAlmostEqual(chain.cost_to_income(8.0, 4.0), 8.0 * 1.718695, places=4)
        self.assertIsNone(chain.cost_to_income(None, 4.0))
        self.assertIsNone(chain.cost_to_income(8.0, None))

    def test_the_stress_rows_give_the_high_share_per_group(self):
        levels = {"low": 2, "moderate": 1, "high": 1}
        stress = {"households": 4, "levels": levels,
                  "earners": {1: {"low": 0, "moderate": 1, "high": 1}, 2: {"low": 2, "moderate": 0, "high": 0}},
                  "classes": {"low": {"low": 0, "moderate": 0, "high": 0}, "middle": levels, "high": {"low": 0, "moderate": 0, "high": 0}}}
        bars = views._stress_rows(stress)
        self.assertEqual([l["pct"] for l in bars["levels"]], [50, 25, 25])
        self.assertEqual([(r["label"], r["high_pct"]) for r in bars["rows"]],
                         [("Alone, one income", 50), ("Couple, two incomes", 0), ("Middle income class", 25)])
        self.assertIsNone(views._stress_rows({"households": 0}))

    def test_the_incomes_and_price_to_income_of_the_year(self):
        # alone 30 000 EUR, a couple 1.37 x 30 000 = 41 100 EUR: median 35 550; prices 300 000 x 1.1
        homes = [{"area": "a", "adults": 1, "children": 0, "rented": True, "rent": 800.0, "price": 300_000.0},
                 {"area": "a", "adults": 2, "children": 0, "rented": False, "rent": None, "price": 300_000.0}]
        out = chain.household_distribution(homes, {"a": self._area()}, 2024, 4.0, price_factor=1.1)
        self.assertEqual(out["incomes"]["household"], 35_550)
        self.assertEqual(out["incomes"]["standardised"], 30_000)
        self.assertEqual(out["incomes"]["price"], 330_000)
        self.assertEqual(out["incomes"]["price_to_income"], round(330_000 / 35_550, 2))
        factor = chain.purchase_cost_factor(4.0)
        self.assertEqual(out["incomes"]["purchase_cost"], round(330_000 * factor))
        self.assertEqual(out["incomes"]["cost_to_income"], round(330_000 / 35_550 * factor, 2))

    def test_a_year_after_the_history_is_projected(self):
        history = {2022: 30_000.0, 2023: 31_500.0, 2024: 33_075.0}
        area = self._area(observed=history, trend=chain.income_trend(list(history.items())))
        homes = [{"area": "a", "adults": 1, "children": 0, "rented": True, "rent": 1000.0, "price": None}]
        self.assertTrue(chain.household_distribution(homes, {"a": area}, 2035, 4.0)["projected"])


class HouseholdAssignmentTests(TestCase):
    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        self.hood.onePersonHouseholds_pct = 50.0
        self.hood.save()
        HouseholdSize.objects.create(city=self.city, year=2024, households=1000, onePersonHouseholds=400, population=2600)
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                                geom=make_polygon(257000.0, 470000.0, 30))

    def dwelling(self, i, **kwargs):
        return Property.objects.create(name="p", grossArea=90.0, usageFunction=DWELLING, building=self.building,
                                       geom=Point(257000.0 + i % 29, 470000.0 + i // 29, srid=SRID), **kwargs)

    def test_each_dwelling_gets_a_household_and_a_rerun_is_identical(self):
        for i in range(40):
            self.dwelling(i)
        first = households.assign_households()
        self.assertEqual((first["dwellings"], first["households"], first["alone"], first["couples"]), (40, 40, 20, 20))
        before = sorted(Household.objects.values_list("dwelling_id", "adults", "children"))
        households.assign_households()
        self.assertEqual(Household.objects.count(), 40)
        self.assertEqual(sorted(Household.objects.values_list("dwelling_id", "adults", "children")), before)
        self.assertIn("seed 1", Household.objects.first().method)
        # the multi-person size of the municipality: (2 600 - 400) / (1 000 - 400) = 3.67 persons
        self.assertIn("3.67", Household.objects.first().method)

    def test_a_neighborhood_with_its_mean_size_uses_its_own_multi_person_size(self):
        # buurt: 40 % alone, 2.2 persons per household -> (2.2 - 0.4) / 0.6 = 3.0 persons per multi-person household
        self.hood.onePersonHouseholds_pct, self.hood.avgHouseholdSize = 40.0, 2.2
        self.hood.save()
        for i in range(40):
            self.dwelling(i)
        result = households.assign_households()
        self.assertEqual(result["children"], 24)                  # 24 couples x (3.0 - 2) children
        self.assertIn("multi-person size 3.0 (buurt)", Household.objects.first().method)

    def test_a_neighborhood_without_a_share_uses_the_municipality_and_none_without_either(self):
        self.hood.onePersonHouseholds_pct = None
        self.hood.save()
        for i in range(10):
            self.dwelling(i)
        result = households.assign_households()
        self.assertEqual(result["alone"], 4)                          # 40 % of the municipality
        HouseholdSize.objects.all().delete()
        self.assertEqual(households.assign_households()["no_share"], 10)

    def test_the_income_class_follows_the_cbs_shares_of_the_neighborhood(self):
        for i in range(50):
            self.dwelling(i)
        HousingAffordability.objects.create(neighborhood=self.hood, year=2024, medianIncome=30_000.0, incomeSource="CBS test",
                                            lowIncomeShare_pct=40.0, highIncomeShare_pct=20.0)
        result = households.assign_households()
        self.assertEqual(result["classed"], 50)
        self.assertEqual(Counter(Household.objects.values_list("incomeClass", flat=True)), {"low": 20, "middle": 20, "high": 10})
        self.assertIn("income class", Household.objects.first().method)

    def test_without_cbs_income_shares_there_is_no_class(self):
        self.dwelling(1)
        self.assertEqual(households.assign_households()["classed"], 0)
        self.assertEqual(Household.objects.get().incomeClass, "")

    def test_a_non_dwelling_gets_no_household(self):
        Property.objects.create(name="shop", grossArea=90.0, usageFunction=["Shop function"], building=self.building,
                                geom=Point(257000.0, 470000.0, srid=SRID))
        self.assertEqual(households.assign_households()["dwellings"], 0)


@tag("slow")
class HouseholdDashboardTests(TestCase):
    """Neighborhood income history -> the dashboard's household stress, with the mortgage-rate slider."""

    def setUp(self):
        self.city = make_city(id=153, cityName="Testville", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                           geom=make_polygon(257000.0, 470000.0, 30))
        for year, income in [(2019, 30_000.0), (2020, 31_500.0), (2021, 33_075.0), (2022, 34_729.0), (2023, 36_465.0), (2024, 38_289.0)]:
            HousingAffordability.objects.create(neighborhood=self.hood, year=year, medianIncome=income,
                                                incomeSource="CBS test: standardised income")
        WOZValue.objects.create(neighborhood=self.hood, year=2024, avgWOZ_EUR=300_000.0)
        MortgageRate.objects.create(year=2024, month=6, ratePct=2.0, **chain.MORTGAGE_HEADLINE)
        self.homes = []
        for i in range(20):
            prop = Property.objects.create(name="p", grossArea=90.0, usageFunction=DWELLING, building=building,
                                           geom=Point(257000.0 + i, 470000.0, srid=SRID))
            Household.objects.create(dwelling=prop, adults=1 if i % 2 else 2, children=0, seed=1)
            if i < 8:
                Rentals.objects.create(property=prop, monthlyRent=750.0)
            self.homes.append(prop)

    def _indicators(self, year=2024, **overrides):
        return views._build_indicators(views._get_adminUnit_data("city", "Testville", year), year=year, **overrides)

    def test_inputs_carry_the_history_the_tenure_and_a_price_per_owner(self):
        found, areas = households.household_inputs([self.hood.pk])
        self.assertEqual(len(found), 20)
        self.assertEqual(sum(h["rented"] for h in found), 8)
        self.assertEqual({h["price"] for h in found if not h["rented"]}, {300_000.0})   # the WOZ-based median price
        self.assertEqual(set(areas[self.hood.pk]["observed"]), {2019, 2020, 2021, 2022, 2023, 2024})

    def test_the_card_counts_every_household_and_splits_by_earners(self):
        stress = self._indicators()["household_stress"]
        self.assertEqual(stress["households"], 20)
        self.assertEqual(sum(stress["levels"].values()), 20)
        self.assertEqual(sum(stress["earners"][1].values()) + sum(stress["earners"][2].values()), 20)
        self.assertFalse(stress["projected"])

    def test_a_future_year_uses_the_projected_income(self):
        now, later = self._indicators(year=2024)["household_stress"], self._indicators(year=2040)["household_stress"]
        self.assertFalse(now["projected"])
        self.assertTrue(later["projected"])

    def test_the_market_rent_uses_the_bag_area_without_a_living_area(self):
        # the dwellings carry only grossArea (90 m2, as the PDOK import stores it): the typical dwelling is 90 m2
        self.assertEqual(self._indicators(year=2024)["typical_dwelling_area"], 90.0)

    def test_price_to_income_follows_the_year_beyond_the_records(self):
        now, later = self._indicators(year=2024), self._indicators(year=2040)
        self.assertTrue(now["affordability_from_households"] and later["affordability_from_households"])
        self.assertEqual(now["year_incomes"]["standardised"], 38_289)
        self.assertGreater(later["year_incomes"]["household"], now["year_incomes"]["household"])   # projected income
        self.assertNotEqual(now["affordability_index"], later["affordability_index"])

    def test_without_recorded_mortgages_the_payment_is_the_owners_annuity_of_the_year_and_rate(self):
        # 12 owner dwellings at the WOZ-based 300 000 EUR, no price index: the annuity at the slider's rate
        base, dear = self._indicators(), self._indicators(mortgage_rate_override=6.0)
        self.assertEqual((base["mortgage_basis"], base["total_mortgages"], base["avg_loan_amount"]), ("households", 12, 300_000))
        self.assertAlmostEqual(dear["avg_monthly_payment"], round(chain.median_mortgage(300_000.0, 6.0), 2))
        self.assertGreater(dear["avg_monthly_payment"], base["avg_monthly_payment"])
        self.assertGreater(dear["owner_burden_pct"], base["owner_burden_pct"])
        self.assertEqual(dear["renter_burden_pct"], base["renter_burden_pct"])
        self.assertGreater(dear["cost_burden_pct"], base["cost_burden_pct"])

    def test_the_slider_moves_the_owners_only_and_writes_nothing(self):
        before = self._indicators()["household_stress"]
        moved = self._indicators(mortgage_rate_override=9.0)["household_stress"]
        self.assertGreater(moved["mean_burden_pct"], before["mean_burden_pct"])
        self.assertGreaterEqual(moved["levels"]["high"], before["levels"]["high"])
        self.assertEqual(MortgageRate.objects.count(), 1)
        self.assertEqual(HousingAffordability.objects.filter(neighborhood=self.hood).count(), 6)

    def test_without_households_the_card_asks_for_them(self):
        Household.objects.all().delete()
        out = self._indicators()
        self.assertIsNone(out["household_stress"])
        self.assertTrue(out["household_assignable"])
