from django.test import SimpleTestCase

from housing.calculations import chain


class MeanEquivalenceScaleTests(SimpleTestCase):
    def test_whole_number_of_children(self):
        # 40 % alone, mean 2.2 persons: the others are 3 persons = a couple with one child (1.67)
        self.assertAlmostEqual(chain.mean_equivalence_scale(40, 2.2), 0.4 + 0.6 * 1.67)

    def test_interpolates_between_children(self):
        children = (2.3 - 0.3) / 0.7 - 2
        multi = 1.37 + (1.67 - 1.37) * children
        self.assertAlmostEqual(chain.mean_equivalence_scale(30, 2.3), 0.3 + 0.7 * multi)

    def test_edges(self):
        self.assertEqual(chain.mean_equivalence_scale(100, 1.0), 1.0)
        self.assertAlmostEqual(chain.mean_equivalence_scale(0, 1.5), 1.37)   # never fewer than a couple
        self.assertIsNone(chain.mean_equivalence_scale(None, 2.0))


class AreaIncomeTests(SimpleTestCase):
    HISTORIES = {
        "a": ({2020: 30000, 2021: 31000}, {"last_year": 2021, "last_income": 31000, "growth_pct": 2.0}),
        "b": ({2021: 20000}, {"last_year": 2021, "last_income": 20000, "growth_pct": 0.0}),
    }

    def test_household_weighted_mean_of_an_observed_year(self):
        income, projected = chain.area_income(self.HISTORIES, {"a": 100, "b": 300}, 2021)
        self.assertAlmostEqual(income, 22750.0)
        self.assertFalse(projected)

    def test_projected_year(self):
        income, projected = chain.area_income(self.HISTORIES, {"a": 100, "b": 300}, 2023)
        self.assertAlmostEqual(income, (31000 * 1.02 ** 2 * 100 + 20000 * 300) / 400)
        self.assertTrue(projected)

    def test_no_income(self):
        self.assertEqual(chain.area_income({}, {}, 2021), (None, False))
